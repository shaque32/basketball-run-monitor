# Read-only market data and local paper trading only. No target places an order.
PY ?= python

.PHONY: demo test record replay evaluate serve

demo:            ## offline synthetic demo, then the test suite (no network, no secrets)
	$(PY) -m runmon demo

test:
	$(PY) -m pytest -q

record:          ## forward recorder with the paper engine; HOURS=6 OUT=data/live; add SERVE=1 for the viewer
	$(PY) -m runmon record --out $(or $(OUT),data/live) --hours $(or $(HOURS),6) $(if $(SERVE),--serve --host 0.0.0.0,)

replay:          ## EVENT=KXNBAGAME-... or LOG=path/to/log.jsonl
	$(PY) -m runmon replay $(if $(LOG),--log $(LOG),--event $(EVENT)) $(if $(SERVE),--serve,)

evaluate:        ## print the stored results and re-render docs/SCORECARD.md
	$(PY) -m runmon evaluate

serve:           ## viewer and paper dashboard (synthetic demo log unless LOG= is given)
	$(PY) -m runmon serve $(if $(LOG),--log $(LOG),--demo)
