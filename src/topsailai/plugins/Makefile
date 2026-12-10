# Independent plugin tests; author: DawsonLin.
UV ?= uv
# `:=` (not `?=`) so an exported PYTHON in the caller shell cannot silently
# replace uv with a bare interpreter. A command-line override still wins.
PYTHON := $(UV) run python
WORKSPACE := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
CORE_ROOT := $(abspath $(WORKSPACE)/..)
TEMP_ROOT := $(CORE_ROOT)/.tmp/plugins-workspace
TESTS_ROOT := $(WORKSPACE)/tests
# One folder per plugin category (tools/, hooks/, ...). Discovery is by folder,
# so adding a category needs no Makefile edit.
CATEGORY_DIRS := $(patsubst %/,%,$(sort $(dir $(wildcard $(TESTS_ROOT)/*/*.py))))
empty :=
space := $(empty) $(empty)
CATEGORY_PATH := $(subst $(space),:,$(strip $(CATEGORY_DIRS)))
BDD_FILES := $(sort $(wildcard $(TESTS_ROOT)/*/test_*_bdd.py))
UNIT_IGNORE := $(addprefix --ignore=,$(BDD_FILES))
TEST_ENV := PYTHONPATH=$(WORKSPACE)/tools:$(TESTS_ROOT):$(CATEGORY_PATH):$(CORE_ROOT):$(abspath $(CORE_ROOT)/..) PYTHONDONTWRITEBYTECODE=1 TMPDIR=$(TEMP_ROOT) TOPSAILAI_HOME=$(TEMP_ROOT)/home TOPSAILAI_EVENTS_ENABLED=0
PYTEST_FLAGS = -q --color=no --tb=short --disable-warnings -p no:cacheprovider --basetemp=$(TEMP_ROOT)/runs/$@

.PHONY: test test-unit test-bdd
test: test-unit test-bdd

test-unit:
	@mkdir -p $(TEMP_ROOT)/runs
	cd $(WORKSPACE) && $(TEST_ENV) $(PYTHON) -B -m pytest $(PYTEST_FLAGS) $(TESTS_ROOT) $(UNIT_IGNORE)

test-bdd:
	@test -n "$(BDD_FILES)" || { echo "no BDD files under $(TESTS_ROOT)/*/"; exit 1; }
	@mkdir -p $(TEMP_ROOT)/runs
	cd $(WORKSPACE) && $(TEST_ENV) $(PYTHON) -B -m pytest $(PYTEST_FLAGS) $(BDD_FILES)
