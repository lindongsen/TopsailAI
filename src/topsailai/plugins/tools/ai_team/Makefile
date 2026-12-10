# Independent plugin workspace tests; author: DawsonLin.
# This workspace owns one plugin_* package and its tests. It is runnable on its
# own (`make test` here) and is also driven by the plugins root Makefile.
UV ?= uv
# `:=` (not `?=`) so an exported PYTHON in the caller shell cannot silently
# replace uv with a bare interpreter. A command-line override still wins.
PYTHON := $(UV) run python
WORKSPACE := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
# plugins/<category>/<workspace> -> the topsailai package root.
CORE_ROOT := $(abspath $(WORKSPACE)/../../..)
WORKSPACE_NAME := $(notdir $(WORKSPACE))
TEMP_ROOT := $(CORE_ROOT)/.tmp/plugins-workspace/$(WORKSPACE_NAME)
TESTS_ROOT := $(WORKSPACE)/tests
# The workspace owns exactly one plugin package, named by the plugin_* convention.
PLUGIN_DIRS := $(sort $(wildcard $(WORKSPACE)/plugin_*))
# BDD scenarios live in their own folder here, so the unit run excludes the whole
# folder instead of a per-file list.
BDD_ROOT := $(TESTS_ROOT)/bdd
BDD_FILES := $(sort $(wildcard $(BDD_ROOT)/test_*.py))
UNIT_IGNORE := --ignore=$(BDD_ROOT)
empty :=
space := $(empty) $(empty)
# The plugin package folder goes on the path so a test imports a tool module by
# bare name; tests/ goes on it so a shared helper is importable the same way.
PLUGIN_PATH := $(subst $(space),:,$(strip $(PLUGIN_DIRS)))
# The workspace root goes on the path before CORE_ROOT so `tests` resolves to this
# workspace's own test package. CORE_ROOT also owns a `tests` package, and a bare
# `tests.bdd.support...` import would otherwise bind to the core one and fail.
TEST_ENV := PYTHONPATH=$(WORKSPACE):$(PLUGIN_PATH):$(TESTS_ROOT):$(CORE_ROOT):$(abspath $(CORE_ROOT)/..) PYTHONDONTWRITEBYTECODE=1 TMPDIR=$(TEMP_ROOT) TOPSAILAI_HOME=$(TEMP_ROOT)/home TOPSAILAI_EVENTS_ENABLED=0
PYTEST_FLAGS = -q --color=no --tb=short --disable-warnings -p no:cacheprovider --basetemp=$(TEMP_ROOT)/runs/$@

.PHONY: test test-unit test-bdd

test: test-unit test-bdd

test-unit:
	@test -n "$(PLUGIN_DIRS)" || { echo "no plugin_* package in $(WORKSPACE)"; exit 1; }
	@mkdir -p $(TEMP_ROOT)/runs
	cd $(WORKSPACE) && $(TEST_ENV) $(PYTHON) -B -m pytest $(PYTEST_FLAGS) $(TESTS_ROOT) $(UNIT_IGNORE)

test-bdd:
	@test -n "$(BDD_FILES)" || { echo "no BDD files under $(BDD_ROOT)"; exit 1; }
	@mkdir -p $(TEMP_ROOT)/runs
	cd $(WORKSPACE) && $(TEST_ENV) $(PYTHON) -B -m pytest $(PYTEST_FLAGS) $(BDD_FILES)
