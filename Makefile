# TopsailAI Makefile
#
# Targets:
#   deb           - Build the TopsailAI core-agent binary deb package (development)
#   image         - Build the Docker image from the deb (development)
#   release       - Build, tag and push a release; REVISION defaults to 1
#   clean         - Remove build artifacts
#   build-deb     - Compatibility alias for deb
#   build-docker  - Compatibility alias for image
# Environment:
#   OUTPUT_DIR    - deb output directory (default: build/output)
#   DOCKER_TAG    - docker image tag (default: topsailai:<deb version>, e.g.
#                   topsailai:0.1.0-0.dev20261211214500.abc1234)
#
# A plain build is a development build: it produces
# 0.x.y-0.dev<commit-time>.<short-commit> and never moves latest. Releasing is a
# separate, explicit command, because one entry point is the only way two people
# cannot release one version with different revisions.

# Auto-detect project home as the directory containing this Makefile (portable)
PROJECT_HOME := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
# Absolute output dir based on PROJECT_HOME so dev-tools resolves it correctly.
# After a build, $(OUTPUT_DIR)/.deb/<pkg>/... holds the unpacked staging layout,
# which lets you inspect the packaged folder structure before install.
# Example: tree $(OUTPUT_DIR)/.deb/topsailai/TopsailAI/src | head
OUTPUT_DIR   ?= $(PROJECT_HOME)/build/output

# Archive root. Deliberately no default: a silent default turns "forgot to pass
# it" into "archived somewhere nobody knows", which is the same as not
# archiving. An empty value fails instead.
#
# The archive lives outside every checkout, because a build directory is scratch
# space and `git clean -xdf` deletes untracked files. The script refuses a path
# inside a worktree, so this cannot be pointed at one by accident.
ARCHIVE_DIR   ?=
# The root a release archives into. /opt rather than /srv: / is the system disk
# (92G, 15G free) and filling it breaks apt, journald and /tmp, while /opt is
# the data disk (377G, 38G free) where a full disk only stops builds. The
# archive also sits on the same filesystem as the source, so one rsync migrates
# both and the archive cannot be left behind on an old machine.
RELEASE_ARCHIVE_ROOT ?= /opt/artifacts
# Where the topsailai-data packages are read from when staging the image. That
# project packages itself, so its artifacts live in its own build output, which
# is a different directory from OUTPUT_DIR. It is a separate variable because
# `deb` clears OUTPUT_DIR before packaging, so a data package cannot be kept
# there; pointing the staging step at this directory is what makes the optional
# data package reachable at all. Override it when the sibling project builds
# somewhere else.
DATA_DEB_DIR ?= $(PROJECT_HOME)/src/topsailai_data/build/output
# The image tag is the deb version, read from the artifact that was just built
# rather than recomputed. One build gets one string, so an operator can match a
# running container to an installed package without a lookup table. The
# assignment is recursive so it is evaluated after the deb target has written
# the file, not at parse time.
PKG_VERSION = $(shell ls -t $(OUTPUT_DIR)/topsailai-[0-9]*.deb 2>/dev/null | head -1 | sed 's|.*/topsailai-||; s|\.deb$$||')
# Full 40-character commit for the image label; the short form names the
# sha- tag, because a tag is read by a human and a label by a tool.
PKG_COMMIT = $(shell git -C $(PROJECT_HOME) rev-parse HEAD 2>/dev/null)
PKG_COMMIT_SHORT = $(shell git -C $(PROJECT_HOME) rev-parse --short HEAD 2>/dev/null)
DOCKER_TAG ?= topsailai:$(PKG_VERSION)
# Where the scheduler, weixin and context packages are read from when staging
# the fde base image. Each product packages itself into its own build output, so
# the sibling directories are named here rather than guessed. WEIXIN_DEB_DIR has
# no default: the weixin repository is a separate checkout whose location is a
# site value, and a silent default would stage a stale package from a folder
# nobody chose. An empty value fails the target instead. CONTEXT_DEB_DIR is the
# sibling checkout of the context repository, whose dist/ holds the super_agent
# skill package.
SCHEDULER_DEB_DIR ?= $(PROJECT_HOME)/src/topsailai_scheduler/build/output
WEIXIN_DEB_DIR ?=
CONTEXT_DEB_DIR ?= $(PROJECT_HOME)/../topsailai-context/dist
# The fde base image tag. It carries the core deb version, because the core
# package is the one whose version names the whole chain.
FDE_BASE_TAG ?= topsailai-fde-base:$(PKG_VERSION)
# The release revision. It defaults to 1: 0.x.y-1 is the first packaging of
# upstream 0.x.y, and -2 means the same upstream version repackaged because the
# packaging itself was wrong. It resets to 1 whenever the upstream version
# changes. It is not a build number, not a release counter, and it is not stored
# in VERSION or encoded in the tag name. State it only when it differs from 1.
REVISION ?= 1
# The version scheme a development build must use, forwarded as -s. The packager
# prefers this over build/build.yaml, so a build never modifies a tracked file
# to select its own behaviour. An unknown name is rejected by the packager,
# which prints the accepted list.
#
# Locked with `override` on purpose: `make deb VERSION_SCHEME=semver-release`
# must not turn a development build into a release. The release path is
# `make release` and nothing else, so the public targets carry no parameter that
# decides a release.
override VERSION_SCHEME := semver-dev
# The version a development build must produce, derived from VERSION and the
# commit time. Locked for the same reason: a caller-supplied expectation would
# make the guard compare the artifact against the caller's own claim, which
# proves nothing about what was built.
override EXPECTED_VERSION := $(shell cat $(PROJECT_HOME)/VERSION 2>/dev/null)-0.dev$(shell TZ=UTC git -C $(PROJECT_HOME) show -s --format=%cd --date=format:%Y%m%d%H%M%S HEAD).$(shell git -C $(PROJECT_HOME) rev-parse --short HEAD)
# The version a release produces: 0.x.y-<revision>. A release changes the
# version string, not only the tag, because latest pointing at a string that
# declares itself a development build is worse than no tag at all.
RELEASE_VERSION = $(shell cat $(PROJECT_HOME)/VERSION 2>/dev/null)-$(REVISION)
# The release target's own channel into the build recipes. These are private:
# they are not a public interface, they are not documented as one, and a
# development build ignores them. The release target sets them on the sub-make
# command line, which is the only place they are ever assigned.
_RELEASE_SCHEME =
_RELEASE_EXPECTED =
# The values the recipes actually use. A development build falls back to the
# locked development values above; the release target supplies its own.
_EFFECTIVE_SCHEME = $(if $(_RELEASE_SCHEME),$(_RELEASE_SCHEME),$(VERSION_SCHEME))
_EFFECTIVE_EXPECTED = $(if $(_RELEASE_EXPECTED),$(_RELEASE_EXPECTED),$(EXPECTED_VERSION))
# REQUIRE_NEW_SO: 0 = reuse existing .so files (default, recommended)
#                 1 = force recompilation (debugging only)
# IMPORTANT: Always use REQUIRE_NEW_SO=0. If packaging fails, analyze the
#            root cause instead of setting this variable to work around it.
REQUIRE_NEW_SO ?= 0
# dev-tools is not on the non-login PATH, so resolve it explicitly instead of
# relying on the caller's shell. The default searches PATH first and then the
# standard FHS sbin directory; override with DEV_TOOLS=/path/to/dev-tools when
# the tool lives elsewhere.
DEV_TOOLS ?= $(shell command -v dev-tools 2>/dev/null || echo /usr/local/sbin/dev-tools)

.PHONY: deb image image-fde-base release build-deb build-docker clean help archive deb-archive

## Build the TopsailAI core-agent binary deb package (development build)
deb:
	@echo "==> Building TopsailAI deb packages ($(_EFFECTIVE_SCHEME))..."
	@if [ -z "$(OUTPUT_DIR)" ] || [ "$(OUTPUT_DIR)" = "/" ]; then \
		echo "ERROR: refusing to clear OUTPUT_DIR [$(OUTPUT_DIR)]" >&2; \
		exit 1; \
	fi
	@# Clear the output directory before building. Both the image tag and the
	@# version guard read "the newest deb in OUTPUT_DIR", so a package left by an
	@# earlier build can be read instead of the one just produced. Measured
	@# 2026-12-12: a stale deb survived `make clean` and sat beside the new one.
	@rm -rf $(OUTPUT_DIR)
	@mkdir -p $(OUTPUT_DIR)
	@# REVISION is forwarded unconditionally, not only on the release path: one
	@# unconditional line is one place to get right instead of two branches that
	@# can diverge. It is never empty here because REVISION defaults to 1, which
	@# matters because the packager rejects an empty revision under
	@# semver-release. The packager reads it from the environment.
	@# The scheme is passed as -s, which the packager prefers over build.yaml, so
	@# no build has to modify a tracked file to select its own behaviour. An
	@# unknown scheme name is rejected by the packager itself. A development
	@# build always passes semver-dev, because VERSION_SCHEME is locked; only the
	@# release target supplies a different value, through the private channel.
	@REVISION=$(REVISION) REQUIRE_NEW_SO=$(REQUIRE_NEW_SO) $(DEV_TOOLS) deb-build-cython-py3 -p $(PROJECT_HOME) -o $(OUTPUT_DIR) -s $(_EFFECTIVE_SCHEME)
	@# Fail closed on the artifact's version. The packager is a shared tool from
	@# another repository, so an older copy silently falls back to its legacy
	@# bare-timestamp scheme and still exits 0. Comparing the produced version
	@# against the value derived here from VERSION and the commit time turns that
	@# silent fallback into a build failure instead of a wrong artifact. The
	@# expected value is derived, never supplied by the caller, so the guard
	@# proves what was built rather than restating what was asked for.
	@actual="$$(dpkg-deb -f "$$(ls -t $(OUTPUT_DIR)/topsailai-[0-9]*.deb | head -1)" Version)"; \
	if [ "$$actual" != "$(_EFFECTIVE_EXPECTED)" ]; then \
		echo "ERROR: deb version [$$actual] does not match the contract [$(_EFFECTIVE_EXPECTED)]." >&2; \
		echo "       The packager did not apply the requested version scheme." >&2; \
		exit 1; \
	fi; \
	echo "==> Version contract satisfied: $$actual"
	@echo "==> Done. deb packages are in $(OUTPUT_DIR)/"
	@ls -lh $(OUTPUT_DIR)/*.deb

## Archive the packages already in OUTPUT_DIR
# Separate from `deb` on purpose: a development build carries a timestamped
# version, so archiving every one of them would accumulate a directory per
# build. A release archives, and an operator who wants a development build kept
# can ask for it.
#
# ARCHIVE_DIR has no default, so this target refuses to run without one.
archive:
	@bash $(PROJECT_HOME)/build/archive-artifacts.sh \
		--deb-dir $(OUTPUT_DIR) \
		--archive-root "$(ARCHIVE_DIR)" \
		--project topsailai

## Build the package and archive it in one step
deb-archive: deb archive

## Compatibility alias: existing callers invoke build-deb
build-deb: deb

## Build Docker image from the deb packages (uses docker/Dockerfile.binary)
image: deb
	@if [ -z "$(PKG_VERSION)" ]; then \
		echo "ERROR: no deb in $(OUTPUT_DIR); cannot derive the image tag" >&2; \
		exit 1; \
	fi
	@echo "==> Building Docker image $(DOCKER_TAG)..."
	@mkdir -p docker/deb-output
	@# The staging filename is fixed on purpose: Docker does not expand a build
	@# argument inside a COPY source path, so the Dockerfile needs one stable
	@# name. The real version travels as a build argument and an image label, so
	@# the fixed name never hides which build the image carries.
	@cp -f $$(ls -t $(OUTPUT_DIR)/topsailai-[0-9]*.deb | head -1) docker/deb-output/topsailai-1.0.deb
	@# topsailai-data is packaged by its own repository (TopsailAI-Data), which
	@# writes its packages to its own build output. Read them from there, never
	@# from OUTPUT_DIR: `deb` clears OUTPUT_DIR before packaging, so a data
	@# package placed in OUTPUT_DIR could not survive to this point.
	@# Only the client package is staged. The glob cannot match the server package
	@# because "server" is not a digit, and that is deliberate: the server package
	@# carries no executable, only the skill that documents `serve`, and this image
	@# runs no server. It depends on the client, so an operator who wants it can
	@# install it inside the container.
	@if ls $(DATA_DEB_DIR)/topsailai-data-[0-9]*.deb >/dev/null 2>&1; then \
		cp -f $$(ls -t $(DATA_DEB_DIR)/topsailai-data-[0-9]*.deb | head -1) docker/deb-output/topsailai-data-1.0.deb; \
		echo "==> Staged topsailai-data client deb from $(DATA_DEB_DIR)"; \
	else \
		: > docker/deb-output/topsailai-data-1.0.deb; \
		echo "==> No topsailai-data deb in $(DATA_DEB_DIR); staged an empty placeholder"; \
	fi
	@# Resolve the repo-root .env.local symlink to its real file so Docker can COPY it
	@# (Docker cannot follow symlinks that point outside the build context).
	@cp -fL .env.local docker/.env.local
	@# Use host networking: the Docker daemon runs with iptables=false, so the
	@# default bridge cannot reach the internet (uv pip install needs pypi.org).
	@docker build --network=host -f docker/Dockerfile.binary \
		--build-arg PKG_VERSION=$(PKG_VERSION) \
		--build-arg PKG_COMMIT=$(PKG_COMMIT) \
		--label org.opencontainers.image.version=$(PKG_VERSION) \
		--label org.opencontainers.image.revision=$(PKG_COMMIT) \
		-t $(DOCKER_TAG) .
	@echo "==> Done. Docker image $(DOCKER_TAG) built."

## Compatibility alias: existing callers invoke build-docker
build-docker: image

## Build the fde base image: the bottom of the three-image chain
##   topsailai-fde-base -> topsailai-desktop -> trutex-business-management-system
##
## The image installs the deb packages of five products, so it needs the core
## package (built by `deb`), the data package, the scheduler package, the weixin
## packages and the context package. The sibling directories are read, never
## rebuilt: each product packages itself, and rebuilding another repository from
## here would make one target own five repositories' artifacts.
##
## Usage: make image-fde-base WEIXIN_DEB_DIR=<folder holding the weixin debs>
image-fde-base: deb
	@if [ -z "$(WEIXIN_DEB_DIR)" ]; then \
		echo "ERROR: WEIXIN_DEB_DIR is not set; it names the folder holding the weixin debs" >&2; \
		echo "       usage: make image-fde-base WEIXIN_DEB_DIR=<folder>" >&2; \
		exit 1; \
	fi
	@if [ -z "$(PKG_VERSION)" ]; then \
		echo "ERROR: no deb in $(OUTPUT_DIR); cannot derive the image tag" >&2; \
		exit 1; \
	fi
	@echo "==> Staging the six packages for $(FDE_BASE_TAG)..."
	@rm -rf docker/fde-base-debs
	@mkdir -p docker/fde-base-debs
	@# The staging names are fixed on purpose: Docker does not expand a build
	@# argument inside a COPY source path, so the Dockerfile needs one stable
	@# name per package. The real versions travel as build arguments and image
	@# labels, so a fixed name never hides which build the image carries.
	@cp -f $$(ls -t $(OUTPUT_DIR)/topsailai-[0-9]*.deb | head -1) docker/fde-base-debs/topsailai.deb
	@cp -f $$(ls -t $(DATA_DEB_DIR)/topsailai-data-[0-9]*.deb | head -1) docker/fde-base-debs/topsailai-data.deb
	@cp -f $$(ls -t $(SCHEDULER_DEB_DIR)/topsailai-scheduler-[0-9]*.deb | head -1) docker/fde-base-debs/topsailai-scheduler.deb
	@cp -f $$(ls -t $(WEIXIN_DEB_DIR)/topsailai-weixin_[0-9]*.deb | head -1) docker/fde-base-debs/topsailai-weixin.deb
	@cp -f $$(ls -t $(WEIXIN_DEB_DIR)/topsailai-weixin-im-web_[0-9]*.deb | head -1) docker/fde-base-debs/topsailai-weixin-im-web.deb
	@cp -f $$(ls -t $(CONTEXT_DEB_DIR)/topsailai-context-super-agent_[0-9]*.deb | head -1) docker/fde-base-debs/topsailai-context-super-agent.deb
	@ls -lh docker/fde-base-debs/
	@# Use host networking: the Docker daemon runs with iptables=false, so the
	@# default bridge cannot reach the internet (uv pip install needs pypi.org).
	@docker build --network=host -f docker/Dockerfile.fde-base \
		--build-arg PKG_VERSION=$(PKG_VERSION) \
		--build-arg PKG_COMMIT=$(PKG_COMMIT) \
		--label org.opencontainers.image.version=$(PKG_VERSION) \
		--label org.opencontainers.image.revision=$(PKG_COMMIT) \
		-t $(FDE_BASE_TAG) .
	@echo "==> Done. Docker image $(FDE_BASE_TAG) built."

## Release: build the package and image with a release version, tag and push it
## Usage: make release            (REVISION defaults to 1)
##        make release REVISION=2  (repackaging an already-released version)
release:
	@# Refuse before acting. Every mechanical condition is checked here, while
	@# the release is still reversible, because a tag is the moment a version
	@# becomes real. REVISION defaults to 1, so "missing" is not a condition to
	@# check; the value only has to be a positive integer.
	@case "$(REVISION)" in \
		''|*[!0-9]*) echo "ERROR: REVISION [$(REVISION)] must be a positive integer" >&2; exit 1;; \
	esac
	@if [ "$(REVISION)" = "0" ]; then \
		echo "ERROR: REVISION must be non-zero; revision 0 is the development revision" >&2; \
		exit 1; \
	fi
	@if [ -n "$$(git -C $(PROJECT_HOME) status --porcelain)" ]; then \
		echo "ERROR: the working tree is dirty; a release must be built from a commit" >&2; \
		git -C $(PROJECT_HOME) status --porcelain >&2; \
		exit 1; \
	fi
	@if ! git -C $(PROJECT_HOME) show HEAD:VERSION >/dev/null 2>&1; then \
		echo "ERROR: HEAD does not contain VERSION; commit it before releasing" >&2; \
		exit 1; \
	fi
	@if [ "$$(git -C $(PROJECT_HOME) show HEAD:VERSION)" != "$$(cat $(PROJECT_HOME)/VERSION)" ]; then \
		echo "ERROR: VERSION [$$(cat $(PROJECT_HOME)/VERSION)] differs from the value in HEAD [$$(git -C $(PROJECT_HOME) show HEAD:VERSION)]" >&2; \
		exit 1; \
	fi
	@if ! echo "$(RELEASE_VERSION)" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+-[1-9][0-9]*$$'; then \
		echo "ERROR: [$(RELEASE_VERSION)] is not a 0.x.y-<revision> release version" >&2; \
		exit 1; \
	fi
	@if git -C $(PROJECT_HOME) rev-parse -q --verify "refs/tags/v$$(cat $(PROJECT_HOME)/VERSION)" >/dev/null; then \
		tag_commit=$$(git -C $(PROJECT_HOME) rev-list -n1 "v$$(cat $(PROJECT_HOME)/VERSION)"); \
		head_commit=$$(git -C $(PROJECT_HOME) rev-parse HEAD); \
		if [ "$$tag_commit" = "$$head_commit" ]; then \
			echo "==> tag v$$(cat $(PROJECT_HOME)/VERSION) already points at HEAD; nothing to release"; \
			exit 0; \
		else \
			echo "ERROR: tag v$$(cat $(PROJECT_HOME)/VERSION) exists but points at $$tag_commit, not HEAD ($$head_commit)" >&2; \
			echo "       A tag is never moved or duplicated; ship a new version instead." >&2; \
			exit 1; \
		fi; \
	fi
	@# Print the version before anything irreversible happens, so a wrong value
	@# is visible while it is still reversible.
	@echo "==> Releasing $(RELEASE_VERSION) from commit $$(git -C $(PROJECT_HOME) rev-parse HEAD)"
	@echo "==> Tag will be v$$(cat $(PROJECT_HOME)/VERSION)"
	@# The release target clears the packaging output itself. Do not rely on
	@# `make clean`: a stale package survives it and a "newest artifact in the
	@# directory" lookup then reads the old value.
	@if [ -z "$(OUTPUT_DIR)" ] || [ "$(OUTPUT_DIR)" = "/" ]; then \
		echo "ERROR: refusing to clear OUTPUT_DIR [$(OUTPUT_DIR)]" >&2; \
		exit 1; \
	fi
	@rm -rf $(OUTPUT_DIR)
	@# Build the package with the release version. The release target is the only
	@# place that supplies a release scheme and a release expectation, and it does
	@# so through the private _RELEASE_* channel, because the public
	@# VERSION_SCHEME and EXPECTED_VERSION are locked to the development values.
	@# The deb recipe forwards the scheme to the packager as -s, which overrides
	@# build.yaml, and then compares the produced version against the release
	@# expectation, so a packager that cannot produce a release version fails the
	@# build instead of letting a development string be tagged as a release.
	@$(MAKE) --no-print-directory deb _RELEASE_SCHEME=semver-release _RELEASE_EXPECTED=$(RELEASE_VERSION)
	@# image depends on deb, so it rebuilds the package. It must carry the same
	@# expected version, or it replaces the release deb with a development one
	@# and the image is tagged from the wrong string.
	@$(MAKE) --no-print-directory image _RELEASE_SCHEME=semver-release _RELEASE_EXPECTED=$(RELEASE_VERSION)
	@# A release publishes the immutable sha-<commit> tag and moves latest. The
	@# tag string is the release version, never a development string.
	@# The source is RELEASE_VERSION, not $(DOCKER_TAG). $(DOCKER_TAG) depends on
	@# PKG_VERSION, which reads the newest deb in OUTPUT_DIR, and a recipe expands
	@# every $(...) once before its first line runs. Inside this recipe that
	@# lookup therefore sees OUTPUT_DIR as it was before `deb` wrote anything:
	@# after `make clean` the tag expanded to the empty string and `docker tag`
	@# failed with "invalid reference format", and with a stale package present it
	@# silently tagged a development version. RELEASE_VERSION is derived from
	@# VERSION and REVISION, so it is known at parse time and cannot be empty.
	@if ! docker image inspect "topsailai:$(RELEASE_VERSION)" >/dev/null 2>&1; then \
		echo "ERROR: image topsailai:$(RELEASE_VERSION) was not built; cannot tag it" >&2; \
		exit 1; \
	fi
	@# Archive after the image-existence check and before the first irreversible
	@# step, which is tagging the image and then the git tag. Archiving an
	@# unverified artifact is worse than not archiving: it gives a bad package the
	@# appearance of a record. Deliberately not written as $(MAKE), because make
	@# executes a recipe line containing $(MAKE) even under -n, so a dry run would
	@# really archive.
	@bash $(PROJECT_HOME)/build/archive-artifacts.sh \
		--deb-dir $(OUTPUT_DIR) \
		--archive-root $(RELEASE_ARCHIVE_ROOT) \
		--project topsailai || exit 1
	@docker tag "topsailai:$(RELEASE_VERSION)" topsailai:sha-$(PKG_COMMIT_SHORT)
	@docker tag "topsailai:$(RELEASE_VERSION)" topsailai:latest
	@echo "==> Tagged topsailai:sha-$(PKG_COMMIT_SHORT) and topsailai:latest"
	@# Annotated, not lightweight: the release record then survives independently
	@# of the commit.
	@git -C $(PROJECT_HOME) tag -a "v$$(cat $(PROJECT_HOME)/VERSION)" -m "Release v$$(cat $(PROJECT_HOME)/VERSION)"
	@# A local-only tag is invisible to CI and to every other checkout, so a
	@# command named release that leaves the tag local has not released anything.
	@git -C $(PROJECT_HOME) push origin "v$$(cat $(PROJECT_HOME)/VERSION)"
	@# Verify on the remote, not locally: a local tag proves nothing. Compare the
	@# peeled tag commit against HEAD, because a ref that merely exists may point
	@# at a different commit, for example a tag left by an earlier attempt.
	@remote_commit=$$(git -C $(PROJECT_HOME) ls-remote --tags origin "refs/tags/v$$(cat $(PROJECT_HOME)/VERSION)^{}" | awk '{print $$1}'); \
	if [ -z "$$remote_commit" ]; then \
		echo "ERROR: tag v$$(cat $(PROJECT_HOME)/VERSION) is not visible on origin" >&2; \
		exit 1; \
	fi; \
	if [ "$$remote_commit" != "$$(git -C $(PROJECT_HOME) rev-parse HEAD)" ]; then \
		echo "ERROR: tag v$$(cat $(PROJECT_HOME)/VERSION) on origin points at [$$remote_commit], not at HEAD [$$(git -C $(PROJECT_HOME) rev-parse HEAD)]" >&2; \
		exit 1; \
	fi; \
	echo "==> Verified on origin: tag v$$(cat $(PROJECT_HOME)/VERSION) points at $$remote_commit"
	@echo "==> Released $(RELEASE_VERSION); tag v$$(cat $(PROJECT_HOME)/VERSION) is on origin"
	@echo "==> Note: this proves someone ran the command, not who approved it."

## Remove build artifacts
clean:
	@echo "==> Cleaning build artifacts..."
	@rm -rf $(OUTPUT_DIR)
	@rm -rf docker/deb-output
	@rm -f docker/.env.local
	@echo "==> Done."

## Show this help message
help:
	@echo "Usage:"
	@echo "  make <target>"
	@echo ""
	@echo "Targets:"
	@echo "  deb            Build the TopsailAI core-agent binary deb package (development)"
	@echo "  image          Build Docker image from the deb packages (development)"
	@echo "  release        Build, tag and push a release; REVISION defaults to 1"
	@echo "  clean          Remove build artifacts"
	@echo "  help           Show this help message"
	@echo ""
	@echo "A plain build is a development build and never moves latest."
	@echo "Releasing is: make release   (REVISION defaults to 1; use REVISION=2 to repackage)"
