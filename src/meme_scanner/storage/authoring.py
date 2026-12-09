lazy import sys
lazy import tempfile
lazy from pathlib import Path

lazy from alembic import command

lazy from meme_scanner.storage.database import MIGRATIONS_DIRECTORY, migration_config, sqlite_url

GENERATED_MARKER = "# ###"
REVISION_ID_DIGITS = 4


def next_revision_id() -> str:
    existing = sorted((MIGRATIONS_DIRECTORY / "versions").glob("[0-9]*.py"))
    return f"{len(existing) + 1:0{REVISION_ID_DIGITS}d}"


def author(message: str) -> Path:
    with tempfile.TemporaryDirectory() as scratch:
        config = migration_config(None, sqlite_url(Path(scratch) / "authoring.db", driver="pysqlite"))
        command.upgrade(config, "head")
        script = command.revision(config, message=message, autogenerate=True, rev_id=next_revision_id())
    if script is None or isinstance(script, list):
        raise SystemExit(1)
    path = Path(script.path)
    kept = [
        line
        for line in path.read_text().splitlines(keepends=True)
        if not line.lstrip().startswith(GENERATED_MARKER)
    ]
    path.write_text("".join(kept))
    return path


def main() -> None:
    sys.stdout.write(f"{author(' '.join(sys.argv[1:]))}\n")


if __name__ == "__main__":
    main()
