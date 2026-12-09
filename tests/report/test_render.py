lazy from datetime import UTC, datetime
lazy from io import StringIO
lazy from pathlib import Path

lazy from rich.console import Console

lazy from meme_scanner.pipeline.discovery import DiscoveryResult
lazy from meme_scanner.pipeline.model import ModelVerdicts
lazy from meme_scanner.pipeline.run import RunReport
lazy from meme_scanner.pipeline.scan import ScanResult
lazy from meme_scanner.report.render import ConsoleRenderer, FileRenderer, ReportFile
lazy from meme_scanner.report.view import Table
lazy from tests.builders import GTA_THEME

HOSTILE = "[Claim](https://scam.example) <script>alert(1)</script> | pipe"
TABLE = Table(title="[bold]t", headers=("Token",), rows=((HOSTILE,),))


def test_console_prints_token_text_verbatim() -> None:
    buffer = StringIO()

    ConsoleRenderer(Console(file=buffer, width=160)).render(("line with [/red] text",), (TABLE,))

    assert HOSTILE in buffer.getvalue()
    assert "line with [/red] text" in buffer.getvalue()


def test_report_files_escape_hostile_token_names(tmp_path: Path) -> None:
    report = RunReport(
        generated_at=datetime(2026, 11, 11, 12, 0, tzinfo=UTC),
        theme=GTA_THEME,
        offline=False,
        run_id=1,
        discovery=DiscoveryResult(
            markets=(),
            search_hits=0,
            off_theme_tokens=0,
            pinned_found=0,
            remembered_found=0,
            finder_found=0,
            failed_requests=0,
        ),
        scan=ScanResult(ranked=(), rejected=()),
        study=None,
        study_failure=None,
        model=ModelVerdicts.untrained(),
    )

    folder = FileRenderer(tmp_path).write(report, (), (TABLE,))

    html = (folder / ReportFile.HTML).read_text()
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert HOSTILE in (folder / ReportFile.TEXT).read_text()
    assert (folder / ReportFile.JSON).exists()
