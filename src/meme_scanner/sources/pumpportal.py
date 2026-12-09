lazy import logging
lazy from collections.abc import Callable
lazy from datetime import datetime, timedelta
lazy from enum import StrEnum
lazy from typing import Annotated, Literal, override

lazy from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

lazy from meme_scanner.domain.trading import CurveLaunch, LaunchedCoin
lazy from meme_scanner.settings import StreamHost, StreamSettings
lazy from meme_scanner.sources.ports import LaunchFeed, LaunchListener, StreamSocket
lazy from meme_scanner.sources.stream import StreamKeeper, StreamSession

logger = logging.getLogger(__name__)


class PumpMethod(StrEnum):
    NEW_TOKENS = "subscribeNewToken"


class PumpTxType(StrEnum):
    CREATE = "create"


class PumpPool(StrEnum):
    PUMP = "pump"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class PumpSubscription(_Schema):
    method: PumpMethod


class PumpCreation(_Schema):
    tx_type: Literal[PumpTxType.CREATE] = Field(alias="txType")
    pool: Literal[PumpPool.PUMP]
    mint: str
    name: str
    symbol: str
    creator_sol: float = Field(alias="solAmount", ge=0)
    creator_tokens: float = Field(alias="initialBuy", ge=0)
    curve_sol: float = Field(alias="vSolInBondingCurve", gt=0)
    curve_tokens: float = Field(alias="vTokensInBondingCurve", gt=0)

    def launch(self, seen_at: datetime) -> CurveLaunch:
        coin = LaunchedCoin(
            mint=self.mint,
            symbol=self.symbol,
            name=self.name,
            created_at=seen_at,
            authorities_revoked=True,
        )
        return CurveLaunch(coin, self.creator_sol, self.creator_tokens, self.curve_sol, self.curve_tokens)


class OffCurveCreation(_Schema):
    tx_type: Literal[PumpTxType.CREATE] = Field(alias="txType")
    pool: str
    mint: str


class PumpNotice(_Schema):
    message: str


_FRAME = TypeAdapter(
    Annotated[PumpCreation | OffCurveCreation | PumpNotice, Field(union_mode="left_to_right")]
)


class _CreationSession(StreamSession):
    def __init__(
        self, listener: LaunchListener, settings: StreamSettings, clock: Callable[[], datetime]
    ) -> None:
        self._listener = listener
        self._settings = settings
        self._clock = clock

    @property
    @override
    def url(self) -> str:
        return StreamHost.PUMPPORTAL.url

    @property
    @override
    def silence(self) -> timedelta | None:
        return self._settings.launch_silence

    @override
    async def opened(self, socket: StreamSocket) -> None:
        await socket.send(PumpSubscription(method=PumpMethod.NEW_TOKENS))

    @override
    async def received(self, frame: str) -> None:
        try:
            parsed = _FRAME.validate_json(frame)
        except ValidationError as error:
            logger.warning("unreadable PumpPortal frame skipped: %s", error)
            return
        match parsed:
            case PumpNotice(message=message):
                logger.info("PumpPortal: %s", message)
            case PumpCreation():
                await self._listener.launched(parsed.launch(self._clock()))
            case OffCurveCreation(pool=pool, mint=mint):
                logger.debug("launch %s on the %s pool left to the search", mint, pool)

    @override
    def closed(self) -> None:
        return


class PumpPortalLaunches(LaunchFeed):
    def __init__(self, keeper: StreamKeeper, settings: StreamSettings, clock: Callable[[], datetime]) -> None:
        self._keeper = keeper
        self._settings = settings
        self._clock = clock

    @override
    async def run(self, listener: LaunchListener) -> None:
        await self._keeper.keep(_CreationSession(listener, self._settings, self._clock))
