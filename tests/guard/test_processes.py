lazy import subprocess

lazy from meme_scanner.guard.processes import ProcessEntry, ProcessTable

SUPERVISOR = ProcessEntry(35675, 1, 35675, "/bin/bash /tmp/runner/trader_plain.sh")
TRADER = ProcessEntry(
    4242, 35675, 35675, "/repo/.venv/bin/python3 /repo/.venv/bin/meme-scanner trade run --live"
)
TAIL = ProcessEntry(77, 1, 77, "/usr/bin/tail -F logs[1].txt")
LISTING = (
    "    1     0     1 /sbin/launchd\n"
    f"35675     1 35675 {SUPERVISOR.command}\n"
    f" 4242 35675 35675 {TRADER.command}\n"
    f"   77     1    77 {TAIL.command}\n"
    "\n"
)


def test_a_ps_listing_becomes_entries_with_parents_groups_and_full_command_lines() -> None:
    assert ProcessTable.parse(LISTING).entries == (
        ProcessEntry(1, 0, 1, "/sbin/launchd"),
        SUPERVISOR,
        TRADER,
        TAIL,
    )


def test_a_process_number_reaches_the_process_its_children_and_its_group() -> None:
    table = ProcessTable.parse(LISTING)

    assert table.related_to(35675) == (SUPERVISOR, TRADER)
    assert table.related_to(4242) == (TRADER,)
    assert table.related_to(999) == ()


def test_matching_reads_the_pattern_as_a_regex_and_falls_back_to_plain_text() -> None:
    table = ProcessTable.parse(LISTING)

    assert table.matching("meme-scanner trade (run|basket)") == (TRADER,)
    assert table.matching("logs[1") == (TAIL,)


def test_a_snapshot_lists_a_running_process_with_its_arguments() -> None:
    with subprocess.Popen(("/bin/sleep", "29")) as sleeper:
        try:
            related = ProcessTable.snapshot().related_to(sleeper.pid)
        finally:
            sleeper.kill()

    assert [entry.command for entry in related] == ["/bin/sleep 29"]
