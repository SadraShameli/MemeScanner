lazy import asyncio
lazy import os
lazy from typing import Annotated

lazy import typer

lazy from meme_scanner.guard.hook import GuardContext, GuardHook, HookName, HookPayload, HookPayloadError
lazy from meme_scanner.guard.hooks import HOOK_TYPES
lazy from meme_scanner.guard.processes import ProcessTable
lazy from meme_scanner.settings import Settings

guard_cli = typer.Typer(
    add_completion=False, help="Answer a Claude Code hook: read its JSON on stdin and print the reply"
)


def build_hook(settings: Settings, name: HookName) -> GuardHook:
    context = GuardContext(settings=settings, processes=ProcessTable.snapshot)
    return next(hook for hook in (kind(context) for kind in HOOK_TYPES) if hook.name is name)


@guard_cli.command()
def answer(hook: Annotated[HookName, typer.Argument(help="The hook to answer")]) -> None:
    try:
        payload = HookPayload.parse(typer.get_text_stream("stdin").read())
    except HookPayloadError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    reply = asyncio.run(build_hook(Settings.from_environment(os.environ), hook).reply(payload))
    if reply is not None:
        typer.echo(reply.to_json())


def main() -> None:
    guard_cli()
