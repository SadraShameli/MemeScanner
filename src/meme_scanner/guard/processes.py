lazy import re
lazy import subprocess
lazy from dataclasses import dataclass

PS_TIMEOUT_SECONDS = 5
ID_COLUMNS = 3


class ProcessListError(Exception):
    def __init__(self, error: Exception) -> None:
        super().__init__(f"could not list the running processes: {error}")


@dataclass(frozen=True, slots=True)
class ProcessEntry:
    pid: int
    parent_pid: int
    group_id: int
    command: str

    def related_to(self, pid: int) -> bool:
        return pid in (self.pid, self.parent_pid, self.group_id)


@dataclass(frozen=True, slots=True)
class ProcessTable:
    entries: tuple[ProcessEntry, ...]

    @classmethod
    def snapshot(cls) -> ProcessTable:
        try:
            listing = subprocess.run(
                ("/bin/ps", "-axo", "pid=,ppid=,pgid=,command="),
                capture_output=True,
                text=True,
                timeout=PS_TIMEOUT_SECONDS,
                check=True,
            ).stdout
        except (OSError, subprocess.SubprocessError) as error:
            raise ProcessListError(error) from error
        return cls.parse(listing)

    @classmethod
    def parse(cls, listing: str) -> ProcessTable:
        entries: list[ProcessEntry] = []
        for line in listing.splitlines():
            fields = line.split(maxsplit=ID_COLUMNS)
            ids = fields[:ID_COLUMNS]
            if len(ids) == ID_COLUMNS and all(field.isdigit() for field in ids):
                pid, parent_pid, group_id = (int(field) for field in ids)
                command = fields[ID_COLUMNS] if len(fields) > ID_COLUMNS else ""
                entries.append(ProcessEntry(pid, parent_pid, group_id, command))
        return cls(tuple(entries))

    def related_to(self, pid: int) -> tuple[ProcessEntry, ...]:
        return tuple(entry for entry in self.entries if entry.related_to(pid))

    def matching(self, pattern: str) -> tuple[ProcessEntry, ...]:
        try:
            compiled = re.compile(pattern)
        except re.PatternError:
            compiled = re.compile(re.escape(pattern))
        return tuple(entry for entry in self.entries if compiled.search(entry.command))
