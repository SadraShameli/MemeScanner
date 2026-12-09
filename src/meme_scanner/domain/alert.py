lazy from dataclasses import dataclass
lazy from enum import StrEnum

lazy from meme_scanner.domain.market import TokenRef


class AlertLevel(StrEnum):
    INFO = "info"
    ACTION = "action"
    DANGER = "danger"

    @property
    def marker(self) -> str:
        match self:
            case AlertLevel.INFO:
                return "INFO"
            case AlertLevel.ACTION:
                return "ACTION"
            case AlertLevel.DANGER:
                return "DANGER"


class AlertKind(StrEnum):
    NEW_SAFE_COIN = "new_safe_coin"
    LIQUIDITY_PULLED = "liquidity_pulled"
    INSIDERS_GROWING = "insiders_growing"
    TOP_HOLDERS_GROWING = "top_holders_growing"
    NEWLY_REJECTED = "newly_rejected"
    TAKE_PROFIT = "take_profit"
    STOP_LOSS = "stop_loss"
    POSITION_LIQUIDITY = "position_liquidity"
    RELEASE_COUNTDOWN = "release_countdown"
    FOLLOWED_WALLET_BUY = "followed_wallet_buy"

    @property
    def level(self) -> AlertLevel:
        match self:
            case AlertKind.NEW_SAFE_COIN | AlertKind.RELEASE_COUNTDOWN:
                return AlertLevel.INFO
            case AlertKind.TAKE_PROFIT | AlertKind.NEWLY_REJECTED | AlertKind.FOLLOWED_WALLET_BUY:
                return AlertLevel.ACTION
            case (
                AlertKind.LIQUIDITY_PULLED
                | AlertKind.INSIDERS_GROWING
                | AlertKind.TOP_HOLDERS_GROWING
                | AlertKind.STOP_LOSS
                | AlertKind.POSITION_LIQUIDITY
            ):
                return AlertLevel.DANGER


@dataclass(frozen=True, slots=True)
class Alert:
    kind: AlertKind
    key: str
    headline: str
    details: tuple[str, ...]
    token: TokenRef | None

    def text(self) -> str:
        return "\n".join((f"[{self.kind.level.marker}] {self.headline}", *self.details))


@dataclass(frozen=True, slots=True)
class QueuedAlert:
    key: str
    text: str
