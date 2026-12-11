# TopsailAI Makefile
#
# Targets:
#   build-deb     - Build the TopsailAI core-agent binary deb package
#   build-docker  - Build Docker image from the deb packages (Dockerfile.binary)
#   clean         - Remove build artifacts
# Environment:
#   OUTPUT_DIR    - deb output directory (default: build/output)
#   DOCKER_TAG    - docker image tag (default: topsailai:<deb version>, e.g.
#                   topsailai:0.1.0-0.dev20261211214500.abc1234)
#   RELEASE       - set to 1 to also tag sha-<commit> and move latest (default: 0)

# Auto-detect project home as the directory containing this Makefile (portable)
PROJECT_HOME := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
# Absolute output dir based on PROJECT_HOME so dev-tools resolves it correctly.
# After a build, $(OUTPUT_DIR)/.deb/<pkg>/... holds the unpacked staging layout,
# which lets you inspect the packaged folder structure before install.
# Example: tree $(OUTPUT_DIR)/.deb/topsailai/TopsailAI/src | head
OUTPUT_DIR   ?= $(PROJECT_HOME)/build/output
# The image tag is the deb version, read from the artifact that was just built
# rather than recomputed. One build gets one string, so an operator can match a
# running container to an installed package without a lookup table. The
# assignment is recursive so it is evaluated after build-deb has written the
# file, not at parse time.
PKG_VERSION = $(shell ls -t $(OUTPUT_DIR)/topsailai-[0-9]*.deb 2>/dev/null | head -1 | sed 's|.*/topsailai-||; s|\.deb$$||')
# Full 40-character commit for the image label; the short form names the
# sha- tag, because a tag is read by a human and a label by a tool.
PKG_COMMIT = $(shell git -C $(PROJECT_HOME) rev-parse HEAD 2>/dev/null)
PKG_COMMIT_SHORT = $(shell git -C $(PROJECT_HOME) rev-parse --short HEAD 2>/dev/null)
DOCKER_TAG ?= topsailai:$(PKG_VERSION)
# RELEASE=1 publishes the immutable sha-<commit> tag and moves latest. It proves
# someone typed it, not who: human approval of a release stays a discipline the
# build cannot verify. A development build publishes only its own version tag.
RELEASE ?= 0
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

.PHONY: build-deb build-docker clean help

## Build the TopsailAI core-agent binary deb package
build-deb:
	@echo "==> Building TopsailAI deb packages..."
	@mkdir -p $(OUTPUT_DIR)
	@REQUIRE_NEW_SO=$(REQUIRE_NEW_SO) $(DEV_TOOLS) deb-build-cython-py3 -p $(PROJECT_HOME) -o $(OUTPUT_DIR)
	@# Fail closed on the artifact's version. build.yaml asks the packager for the
	@# semver-dev scheme, but the packager is a shared tool from another
	@# repository, so an older copy silently falls back to its legacy
	@# bare-timestamp scheme and still exits 0. Comparing the produced version
	@# against the value derived here from VERSION and the commit time turns that
	@# silent fallback into a build failure instead of a wrong artifact.
	@expected="$$(cat $(PROJECT_HOME)/VERSION)-0.dev$$(TZ=UTC git -C $(PROJECT_HOME) show -s --format=%cd --date=format:%Y%m%d%H%M%S HEAD).$$(git -C $(PROJECT_HOME) rev-parse --short HEAD)"; \
	actual="$$(dpkg-deb -f "$$(ls -t $(OUTPUT_DIR)/topsailai-[0-9]*.deb | head -1)" Version)"; \
	if [ "$$actual" != "$$expected" ]; then \
		echo "ERROR: deb version [$$actual] does not match the contract [$$expected]." >&2; \
		echo "       The packager did not apply version_scheme: semver-dev." >&2; \
		exit 1; \
	fi; \
	echo "==> Version contract satisfied: $$actual"
	@echo "==> Done. deb packages are in $(OUTPUT_DIR)/"
	@ls -lh $(OUTPUT_DIR)/*.deb

## Build Docker image from the deb packages (uses docker/Dockerfile.binary)
build-docker: build-deb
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
	@# topsailai-data is packaged by its own repository (TopsailAI-Data). Stage its
	@# deb when one is present; otherwise write an empty placeholder, because the
	@# Dockerfile COPY fails when the source path is missing. The Dockerfile treats
	@# an empty file as "not staged" and skips the install.
	@if ls $(OUTPUT_DIR)/topsailai-data-[0-9]*.deb >/dev/null 2>&1; then \
		cp -f $$(ls -t $(OUTPUT_DIR)/topsailai-data-[0-9]*.deb | head -1) docker/deb-output/topsailai-data-1.0.deb; \
		echo "==> Staged topsailai-data deb from $(OUTPUT_DIR)"; \
	else \
		: > docker/deb-output/topsailai-data-1.0.deb; \
		echo "==> No topsailai-data deb in $(OUTPUT_DIR); staged an empty placeholder"; \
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
	@if [ "$(RELEASE)" = "1" ]; then \
		echo "==> RELEASE=1: tagging sha-$(PKG_COMMIT_SHORT) and moving latest"; \
		docker tag $(DOCKER_TAG) topsailai:sha-$(PKG_COMMIT_SHORT); \
		docker tag $(DOCKER_TAG) topsailai:latest; \
	else \
		echo "==> Development build: only $(DOCKER_TAG); latest and sha- tags are not moved"; \
	fi
	@echo "==> Done. Docker image $(DOCKER_TAG) built."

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
	@echo "  build-deb      Build the TopsailAI core-agent binary deb package"
	@echo "  build-docker   Build Docker image from the deb packages (Dockerfile.binary)"
	@echo "  clean          Remove build artifacts"
	@echo "  help           Show this help message"
