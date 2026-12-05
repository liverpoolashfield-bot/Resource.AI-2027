.PHONY: install test lint
install:
	python3 -m venv .venv && . .venv/bin/activate && pip install -e 'core[dev]'
test:
	cd core && pytest -q
lint:
	cd core && ruff check .
