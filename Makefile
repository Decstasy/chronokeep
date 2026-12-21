# Chronokeep — common developer tasks. All Python work goes through uv.
.PHONY: help install test lint fmt run reset-password preview clean docker

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

install:  ## Create the venv and install with dev extras
	uv venv
	uv pip install -e '.[dev]'

test:  ## Run the test suite
	uv run pytest -q

lint:  ## Lint with ruff
	uv run ruff check .

migrate:  ## Apply DB migrations (upgrade to head)
	uv run chronokeep migrate

revision:  ## Autogenerate a migration from model changes: make revision m="add foo"
	uv run alembic revision --autogenerate -m "$(m)"

fmt:  ## Auto-fix lint + format
	uv run ruff check --fix .
	uv run ruff format .

run:  ## Run the web admin + scheduler locally on :8080
	CHRONOKEEP_DATA_DIR=./data CHRONOKEEP_STORAGE_DIR=./backups uv run chronokeep serve --reload

reset-password:  ## Reset a local user's password: make reset-password u=Decstasy
	CHRONOKEEP_DATA_DIR=./data CHRONOKEEP_STORAGE_DIR=./backups uv run chronokeep reset-password $(u)

preview:  ## Render all templates with fixture data into ./_preview
	uv run python scripts/preview.py ./_preview
	@echo "Now: (cd _preview && python -m http.server 8099)"

docker:  ## Build the container image
	docker build -t chronokeep:latest .

clean:  ## Remove build/venv/preview artifacts
	rm -rf .venv _preview dist build *.egg-info .pytest_cache
