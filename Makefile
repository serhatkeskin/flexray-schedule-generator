# frsched: FlexRay schedule generator, timing analysis and CAN / CAN FD comparison
#
# `make` (or `make help`) lists every target and variable.
# A target marked * asks for its parameters when run with no VAR=value on a
# terminal; any VAR=value on the command line runs it without questions.
SHELL := /bin/bash
.DEFAULT_GOAL := help

# ------------------------------------------------------------------ variables
## Cluster description (TOML) for `make schedule`
CLUSTER ?= examples/chassis/cluster.toml
## Communication matrix (CSV) for `make schedule`
KMATRIX ?= examples/chassis/kmatrix.csv
## Output directory for `make schedule`
OUT ?= out/chassis
## What `make check` runs [all|lint|test|c]
SCOPE ?= all

UV := uv run
CC ?= cc
C_FLAGS := -std=c99 -Wall -Wextra -Wpedantic -Werror
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all -g

# ----------------------------------------------------------- interactive mode
PROMPT_schedule := CLUSTER KMATRIX OUT
PROMPT_check    := SCOPE

INTERACTIVE_TARGETS := $(patsubst PROMPT_%,%,$(filter PROMPT_%,$(.VARIABLES)))
GOAL := $(firstword $(or $(MAKECMDGOALS),$(.DEFAULT_GOAL)))
ifeq ($(MAKELEVEL)$(strip $(MAKEOVERRIDES)),0)
ifneq ($(strip $(PROMPT_$(GOAL))),)
include $(shell bash scripts/make/prompt.sh $(firstword $(MAKEFILE_LIST)) $(GOAL) \
  $(foreach v,$(PROMPT_$(GOAL)),'$(v)=$($(v))' '$(v)@choices=$(CHOICES_$(v))'))
endif
endif

.PHONY: help setup schedule docs check _lint _test _c

##@ Help
help: ## Show targets, variables and interactive mode
	@awk -v it=" $(INTERACTIVE_TARGETS) " -v color=$$([ -t 1 ] && [ -z "$$NO_COLOR" ] && echo 1) \
		-f scripts/make/help.awk $(firstword $(MAKEFILE_LIST))

##@ Setup
setup: ## Create the virtual environment with the dev tools
	uv sync

##@ Run
schedule: ## Generate, analyse, simulate and export CLUSTER + KMATRIX into OUT
	$(UV) frsched schedule $(CLUSTER) $(KMATRIX) -o $(OUT)

docs: ## Regenerate the README charts and docs/example-report.md from the example
	$(UV) frsched schedule examples/chassis/cluster.toml examples/chassis/kmatrix.csv -o out/docs
	cp out/docs/*.png docs/img/
	sed 's|](\([a-z_]*\.png\))|](img/\1)|' out/docs/report.md > docs/example-report.md

##@ Quality
check: ## Lint, type-check, test with a coverage gate, build the C checker with sanitizers (SCOPE)
	@case "$(SCOPE)" in \
	  all) $(MAKE) --no-print-directory _lint _test _c ;; \
	  lint|test|c) $(MAKE) --no-print-directory _$(SCOPE) ;; \
	  *) echo "SCOPE must be all, lint, test or c" >&2; exit 2 ;; \
	esac

_lint:
	$(UV) ruff format --check src tests
	$(UV) ruff check src tests
	$(UV) mypy

_test:
	$(UV) pytest --cov --cov-report=term --cov-fail-under=95

_c:
	@mkdir -p out/c
	$(UV) frsched schedule $(CLUSTER) $(KMATRIX) -o out/c --no-plots --seeds 1
	$(CC) $(C_FLAGS) $(SANITIZE) -include $$(ls out/c/*_cfg.h) tests/c/check_schedule.c -o out/c/check
	out/c/check
