.PHONY: install serve try test lint assets doctor clean
install:
	pip install -e ".[dev,keychain,metrics]"
serve:           ## start NEXUS on http://127.0.0.1:7878 and open it
	python -m nexus serve --open
try:             ## same, with the labelled test fixture on, so everything runs before you add a key
	python -m nexus serve --fixture --open
test:
	pytest -q
lint:
	ruff check .
	for f in nexus/web/js/*.js nexus/web/js/ws/*.js; do cp $$f /tmp/nx_check.mjs && node --check /tmp/nx_check.mjs || exit 1; done
assets:          ## rebuild the brain and face meshes from their licensed sources
	pip install -e ".[assets]"
	python scripts/build_brain_mesh.py
	python scripts/build_face_mesh.py
doctor:
	python -m nexus doctor
clean:
	rm -rf .pytest_cache .ruff_cache
