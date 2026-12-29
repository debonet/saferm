
.PHONY: validate
validate:
	concord validate $(ARGS)

.PHONY: spec-coverage
spec-coverage:
	PYTHON="$(CURDIR)/modules/commands/_coverage_runner.py" concord spec-coverage $(ARGS)
