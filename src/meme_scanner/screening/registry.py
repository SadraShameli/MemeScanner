lazy from collections.abc import Iterable

lazy from meme_scanner.screening.rule import RuleContext, RuleStage, ScreeningRule


class RuleSet:
    def __init__(self, rules: tuple[ScreeningRule, ...]) -> None:
        self._rules = rules

    @classmethod
    def build(cls, rule_types: Iterable[type[ScreeningRule]], context: RuleContext) -> RuleSet:
        return cls(tuple(rule_type(context) for rule_type in rule_types))

    def at(self, stage: RuleStage) -> tuple[ScreeningRule, ...]:
        return tuple(rule for rule in self._rules if rule.stage is stage)
