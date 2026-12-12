# Independent plugin workspace aggregator; author: DawsonLin.
# Layout: plugins/<category>/<workspace>/{Makefile,plugin_<name>/,tests/,docs/}.
# Each workspace is independent and runnable on its own; this Makefile only
# discovers them and delegates, so adding a category or a workspace needs no edit
# here. Run a single workspace with `make -C <category>/<workspace> test`.
UV ?= uv
# `:=` (not `?=`) so an exported PYTHON in the caller shell cannot silently
# replace uv with a bare interpreter. A command-line override still wins.
PYTHON := $(UV) run python
WORKSPACE := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
CORE_ROOT := $(abspath $(WORKSPACE)/..)
TEMP_ROOT := $(CORE_ROOT)/.tmp/plugins-workspace
# A workspace is a directory two levels down that owns a Makefile and a tests/
# folder. Discovery is by location, so a new category or workspace is picked up
# automatically.
WORKSPACE_DIRS := $(patsubst %/Makefile,%,$(sort $(wildcard $(WORKSPACE)/*/*/Makefile)))
TESTED_WORKSPACES := $(foreach dir,$(WORKSPACE_DIRS),$(if $(wildcard $(dir)/tests),$(dir),))

.PHONY: test test-unit test-bdd list-workspaces

test: test-unit test-bdd

list-workspaces:
	@for dir in $(TESTED_WORKSPACES); do echo "$${dir#$(WORKSPACE)/}"; done

test-unit:
	@test -n "$(TESTED_WORKSPACES)" || { echo "no workspace under $(WORKSPACE)/*/*/"; exit 1; }
	@mkdir -p $(TEMP_ROOT)/runs
	@status=0; \
	for dir in $(TESTED_WORKSPACES); do \
		echo "==> $(notdir $$dir): test-unit"; \
		$(MAKE) -C $$dir test-unit || status=1; \
	done; \
	exit $$status

test-bdd:
	@test -n "$(TESTED_WORKSPACES)" || { echo "no workspace under $(WORKSPACE)/*/*/"; exit 1; }
	@mkdir -p $(TEMP_ROOT)/runs
	@status=0; \
	for dir in $(TESTED_WORKSPACES); do \
		echo "==> $(notdir $$dir): test-bdd"; \
		$(MAKE) -C $$dir test-bdd || status=1; \
	done; \
	exit $$status
