.PHONY: install demo serve test lint eval figures clean
install:
	pip install -e ".[dev,claude]"
demo:            ## teach MNEMO 30 days of a simulated person, then open the interface
	python -m mnemo demo --open
serve:           ## your own mind, stored in ~/.mnemo
	python -m mnemo serve --open
test:
	pytest -q
lint:
	ruff check .
eval:            ## 12 held-out personas x 60 days, full system and 4 ablations
	python -m eval.run_eval
figures:
	python -m eval.figures
clean:
	rm -rf demo_data reports_ci .pytest_cache .ruff_cache
