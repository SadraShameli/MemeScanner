lazy from collections.abc import Iterator
lazy from io import StringIO
lazy from pathlib import Path

lazy from pydantic import TypeAdapter
lazy from rich.console import Console, RenderableType
lazy from rich.table import Table as RichTable
lazy from rich.text import Text

lazy from meme_scanner.pipeline.run import RunReport
lazy from meme_scanner.report.view import Table

REPORT_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"
REPORT_WIDTH = 220
TITLE_STYLE = "bold"


class ReportFile:
    TEXT = "report.txt"
    HTML = "report.html"
    JSON = "report.json"


def renderables(lines: tuple[str, ...], tables: tuple[Table, ...]) -> Iterator[RenderableType]:
    for line in lines:
        yield Text(line)
    for table in tables:
        rich_table = RichTable(title=Text(table.title), title_justify="left", show_lines=False)
        for header in table.headers:
            rich_table.add_column(Text(header), overflow="fold")
        for row in table.rows:
            rich_table.add_row(*(Text(cell) for cell in row))
        yield rich_table


class ConsoleRenderer:
    def __init__(self, console: Console) -> None:
        self._console = console

    def render(self, lines: tuple[str, ...], tables: tuple[Table, ...]) -> None:
        for renderable in renderables(lines, tables):
            self._console.print(renderable)


class FileRenderer:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def write(self, report: RunReport, lines: tuple[str, ...], tables: tuple[Table, ...]) -> Path:
        target = self._directory / report.theme.key / report.generated_at.strftime(REPORT_TIMESTAMP_FORMAT)
        target.mkdir(parents=True, exist_ok=True)
        recorder = Console(record=True, width=REPORT_WIDTH, file=StringIO())
        recorder.print(Text(f"{report.theme.title} memecoin scan", style=TITLE_STYLE))
        for renderable in renderables(lines, tables):
            recorder.print(renderable)
        (target / ReportFile.TEXT).write_text(recorder.export_text(clear=False), encoding="utf-8")
        (target / ReportFile.HTML).write_text(recorder.export_html(inline_styles=True), encoding="utf-8")
        (target / ReportFile.JSON).write_bytes(TypeAdapter(RunReport).dump_json(report, indent=2))
        return target
