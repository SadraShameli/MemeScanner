lazy from dataclasses import dataclass
lazy from datetime import UTC, date, datetime, time, timedelta
lazy from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class UnlockRegion:
    label: str
    zone_name: str

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.zone_name)


@dataclass(frozen=True, slots=True)
class RegionalUnlock:
    region: UnlockRegion
    instant: datetime

    @property
    def local_time(self) -> datetime:
        return self.instant.astimezone(self.region.zone)

    def remaining(self, now: datetime) -> timedelta:
        return self.instant - now


@dataclass(frozen=True, slots=True)
class ReleaseSchedule:
    title: str
    release_date: date
    local_time: time
    regions: tuple[UnlockRegion, ...]
    reference: UnlockRegion

    def unlock(self, region: UnlockRegion) -> RegionalUnlock:
        local = datetime.combine(self.release_date, self.local_time, tzinfo=region.zone)
        return RegionalUnlock(region=region, instant=local.astimezone(UTC))

    def unlocks(self) -> tuple[RegionalUnlock, ...]:
        return tuple(sorted((self.unlock(region) for region in self.regions), key=lambda u: u.instant))

    @property
    def reference_unlock(self) -> RegionalUnlock:
        return self.unlock(self.reference)
