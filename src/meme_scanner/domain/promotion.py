lazy from dataclasses import dataclass
lazy from datetime import datetime
lazy from enum import StrEnum


class PromotionKind(StrEnum):
    BOOST = "boost"
    AD = "ad"
    PROFILE = "profile"
    TAKEOVER = "takeover"

    @property
    def buys_attention(self) -> bool:
        return self in {PromotionKind.BOOST, PromotionKind.AD}


@dataclass(frozen=True, slots=True)
class PaidPromotion:
    kind: PromotionKind
    paid_at: datetime


@dataclass(frozen=True, slots=True)
class TokenPromotion:
    payments: tuple[PaidPromotion, ...]

    def attention_bought_since(self, start: datetime) -> tuple[PaidPromotion, ...]:
        return tuple(p for p in self.payments if p.kind.buys_attention and p.paid_at >= start)
