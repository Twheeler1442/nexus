.PHONY: install app serve try web web-claude test lint assets doctor clean
install:
	pip install -e ".[dev,keychain,metrics]"
app:             ## start NEXUS and open it in its own window
	python -m nexus app
serve:           ## start NEXUS on http://127.0.0.1:7878 and open it
	python -m nexus serve --open
try:             ## same, with the labelled test fixture on, so everything runs before you add a key
	python -m nexus serve --fixture --open
web:             ## build the browser edition into dist/web and serve it on http://127.0.0.1:8080
	python scripts/build_web.py --edition web --fetch-pyodide
	cd dist/web && python -m http.server 8080
web-claude:      ## build the claude.ai artifact edition into dist/claude
	python scripts/build_web.py --edition claude
test:
	pytest -q
lint:
	ruff check .
	for f in nexus/web/js/*.js nexus/web/js/ws/*.js; do cp $$f /tmp/nx_check.mjs && node --check /tmp/nx_check.mjs || exit 1; done
assets:          ## rebuild the brain and face meshes from their licensed sources
	pip install -e ".[assets]"
	python scripts/build_brain_mesh.py
	python scripts/build_brain_mesh.py --hd
	python scripts/build_face_mesh.py
doctor:
	python -m nexus doctor
clean:
	rm -rf .pytest_cache .ruff_cache
