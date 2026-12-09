.PHONY: format lint typecheck test check migration skills

format:
	uv run ruff format .
	uv run ruff check --fix .

lint:
	uv run ruff format --check .
	uv run ruff check .

typecheck:
	uv run ty check --error-on-warning

test:
	uv run pytest

check: format lint typecheck test

migration:
	uv run python -m meme_scanner.storage.authoring $(m)

skills:
	bunx skills experimental_install --frozen-lockfile -a claude-code
