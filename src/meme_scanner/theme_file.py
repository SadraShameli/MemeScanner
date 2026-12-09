lazy from datetime import date, time
lazy from pathlib import Path
lazy from typing import Self
lazy from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

lazy from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

lazy from meme_scanner.domain.basket import BarSize, Basket, BasketCoin, DipRule
lazy from meme_scanner.domain.candles import StudySubject
lazy from meme_scanner.domain.catalyst import Catalyst, CatalystKind
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenIdentity, TokenRef
lazy from meme_scanner.domain.official import OfficialPresence
lazy from meme_scanner.domain.release import ReleaseSchedule, UnlockRegion
lazy from meme_scanner.domain.theme import Theme

BUNDLED_THEMES = Path(__file__).parent / "themes"
THEME_SUFFIX = ".json"


def locate_theme(choice: str) -> Path:
    candidate = Path(choice)
    if candidate.suffix == THEME_SUFFIX or candidate.exists():
        return candidate
    return BUNDLED_THEMES / f"{choice}{THEME_SUFFIX}"


class ThemeFileError(Exception):
    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"theme file {path} is invalid: {reason}")


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RegionEntry(_Schema):
    label: str
    zone: str

    @field_validator("zone")
    @classmethod
    def _known_zone(cls, zone: str) -> str:
        try:
            ZoneInfo(zone)
        except ZoneInfoNotFoundError as error:
            message = f"unknown time zone {zone}"
            raise ValueError(message) from error
        return zone

    def to_region(self) -> UnlockRegion:
        return UnlockRegion(label=self.label, zone_name=self.zone)


class ReleaseEntry(_Schema):
    title: str
    date: date
    local_time: time = time(0, 0)
    reference: str
    regions: list[RegionEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def _reference_is_a_region(self) -> Self:
        if self.reference not in {r.zone for r in self.regions}:
            message = f"reference zone {self.reference} is not one of the regions"
            raise ValueError(message)
        return self

    def to_schedule(self) -> ReleaseSchedule:
        regions = tuple(r.to_region() for r in self.regions)
        return ReleaseSchedule(
            title=self.title,
            release_date=self.date,
            local_time=self.local_time,
            regions=regions,
            reference=next(r for r in regions if r.zone_name == self.reference),
        )


class SubjectEntry(_Schema):
    chain: Chain
    address: str
    symbol: str
    name: str
    pools: list[str] = Field(min_length=1)

    def to_subject(self) -> StudySubject:
        token = TokenIdentity(chain=self.chain, address=self.address, symbol=self.symbol, name=self.name)
        return StudySubject(token=token, pools=tuple(self.pools))


class CatalystEntry(_Schema):
    key: str
    title: str
    instant: AwareDatetime
    kind: CatalystKind
    subjects: list[SubjectEntry] = Field(default_factory=list)

    def to_catalyst(self) -> Catalyst:
        return Catalyst(
            key=self.key,
            title=self.title,
            instant=self.instant,
            kind=self.kind,
            subjects=tuple(s.to_subject() for s in self.subjects),
        )


class OfficialEntry(_Schema):
    domains: list[str] = Field(default_factory=list)
    pages: list[str] = Field(default_factory=list)
    host_aliases: dict[str, list[str]] = Field(default_factory=dict)

    def to_presence(self) -> OfficialPresence:
        return OfficialPresence.build(
            tuple(self.domains),
            tuple(self.pages),
            {host: tuple(names) for host, names in self.host_aliases.items()},
        )


class PinnedEntry(_Schema):
    chain: Chain
    address: str


class BasketCoinEntry(_Schema):
    address: str
    symbol: str
    weight: float = Field(gt=0)

    def to_coin(self) -> BasketCoin:
        return BasketCoin(address=self.address, symbol=self.symbol, weight=self.weight)


class DipEntry(_Schema):
    ema_hours: int = Field(gt=1)
    below_ema: float = Field(gt=0, lt=1)
    volume_hours: int = Field(gt=0)
    volume_ratio: float = Field(ge=0)
    until: AwareDatetime
    bar: BarSize = BarSize.HOUR

    @model_validator(mode="after")
    def _volume_inside_the_average(self) -> Self:
        if self.volume_hours > self.ema_hours:
            message = "the volume window must fit inside the average window"
            raise ValueError(message)
        return self

    def to_rule(self) -> DipRule:
        return DipRule(
            ema_hours=self.ema_hours,
            below_ema=self.below_ema,
            volume_hours=self.volume_hours,
            volume_ratio=self.volume_ratio,
            until=self.until,
            bar=self.bar,
        )


class BasketEntry(_Schema):
    budget_usd: float = Field(gt=0)
    rounds: list[AwareDatetime] = Field(min_length=1)
    coins: list[BasketCoinEntry] = Field(min_length=1)
    entries: list[DipEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_rounds(self) -> Self:
        if len(set(self.rounds)) != len(self.rounds):
            message = "basket rounds must be unique"
            raise ValueError(message)
        return self

    @model_validator(mode="after")
    def _dips_end_after_every_round(self) -> Self:
        if any(e.until <= max(self.rounds) for e in self.entries):
            message = "the dip window must end after the last basket round"
            raise ValueError(message)
        return self

    def to_basket(self) -> Basket:
        return Basket(
            budget_usd=self.budget_usd,
            rounds=tuple(sorted(self.rounds)),
            coins=tuple(c.to_coin() for c in self.coins),
            entries=tuple(e.to_rule() for e in self.entries),
        )


class ThemeFile(_Schema):
    key: str
    title: str
    queries: list[str] = Field(min_length=1)
    include: list[str] = Field(min_length=1)
    exclude: list[str] = Field(default_factory=list)
    official: OfficialEntry = Field(default_factory=OfficialEntry)
    pinned: list[PinnedEntry] = Field(default_factory=list)
    release: ReleaseEntry | None = None
    catalysts: list[CatalystEntry] = Field(default_factory=list)
    basket: BasketEntry | None = None

    @model_validator(mode="after")
    def _unique_catalyst_keys(self) -> Self:
        keys = [c.key for c in self.catalysts]
        if len(keys) != len(set(keys)):
            message = "catalyst keys must be unique"
            raise ValueError(message)
        return self

    def to_theme(self) -> Theme:
        return Theme(
            key=self.key,
            title=self.title,
            queries=tuple(self.queries),
            include=tuple(self.include),
            exclude=tuple(self.exclude),
            official=self.official.to_presence(),
            pinned=tuple(TokenRef(chain=p.chain, address=p.address) for p in self.pinned),
            release=None if self.release is None else self.release.to_schedule(),
            catalysts=tuple(c.to_catalyst() for c in self.catalysts),
            basket=None if self.basket is None else self.basket.to_basket(),
        )


def load_theme(path: Path) -> Theme:
    try:
        return ThemeFile.model_validate_json(path.read_bytes()).to_theme()
    except FileNotFoundError as error:
        raise ThemeFileError(path, "file not found") from error
    except ValidationError as error:
        raise ThemeFileError(path, str(error)) from error
