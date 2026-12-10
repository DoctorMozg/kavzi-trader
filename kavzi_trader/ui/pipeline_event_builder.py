from kavzi_trader.domain.analyst_decision import AnalystDecisionSchema
from kavzi_trader.domain.scout_check import ScoutCheckSchema
from kavzi_trader.domain.scout_decision import ScoutDecisionSchema
from kavzi_trader.domain.trade_decision import TradeDecisionSchema
from kavzi_trader.ui.event_schemas import (
    UiDecisionCheckSchema,
    UiDecisionEventSchema,
    UiDecisionFactSchema,
)


def _facts(values: dict[str, str]) -> list[UiDecisionFactSchema]:
    return [UiDecisionFactSchema(label=k, value=v) for k, v in values.items()]


def _checks(checks: list[ScoutCheckSchema], kind: str) -> list[UiDecisionCheckSchema]:
    return [
        UiDecisionCheckSchema.model_validate(
            {"name": c.name, "kind": kind, "passed": c.passed, "detail": c.detail}
        )
        for c in checks
    ]


class PipelineEventBuilder:
    """Builds the dashboard events for one Scout -> Analyst -> Trader run."""

    def scout(
        self, ts_ms: int, symbol: str, scout: ScoutDecisionSchema
    ) -> UiDecisionEventSchema:
        inspection = scout.inspection
        return UiDecisionEventSchema(
            ts_ms=ts_ms,
            symbol=symbol,
            stage="scout",
            verdict=scout.verdict,
            summary=scout.reason,
            reasoning=scout.pattern_detected,
            facts=(
                _facts({r.name: r.value for r in inspection.readings})
                if inspection
                else []
            ),
            checks=(
                _checks(inspection.gates, "gate")
                + _checks(inspection.criteria, "criterion")
                if inspection
                else []
            ),
        )

    def analyst(
        self, ts_ms: int, symbol: str, analyst: AnalystDecisionSchema
    ) -> UiDecisionEventSchema:
        validity = "valid" if analyst.setup_valid else "invalid"
        levels = {
            f"{level.level_type.title()} {level.price}": level.reason
            for level in analyst.key_levels.levels
        }
        return UiDecisionEventSchema(
            ts_ms=ts_ms,
            symbol=symbol,
            stage="analyst",
            verdict=analyst.direction if analyst.setup_valid else "INVALID",
            summary=(
                f"Setup {validity}, {analyst.direction}, "
                f"confluence {analyst.confluence_score}/12"
            ),
            reasoning=analyst.reasoning,
            facts=_facts(
                {
                    "Setup": validity,
                    "Direction": analyst.direction,
                    "Confluence": f"{analyst.confluence_score}/12",
                    **levels,
                }
            ),
        )

    def trader(
        self, ts_ms: int, symbol: str, trader: TradeDecisionSchema
    ) -> UiDecisionEventSchema:
        if trader.stop_level_index is not None:
            stop = f"key level #{trader.stop_level_index}"
        elif trader.stop_atr_multiplier is not None:
            stop = f"{trader.stop_atr_multiplier}x ATR"
        else:
            stop = "-"
        entry: str = trader.entry_tactic or "-"
        if trader.entry_level_index is not None:
            entry = f"{entry} at key level #{trader.entry_level_index}"
        return UiDecisionEventSchema(
            ts_ms=ts_ms,
            symbol=symbol,
            stage="trader",
            verdict=trader.action,
            summary=f"{trader.action}, confidence {trader.confidence:.0%}",
            reasoning=trader.reasoning,
            confidence=trader.confidence,
            facts=_facts(
                {
                    "Action": trader.action,
                    "Confidence": f"{trader.confidence:.0%}",
                    "Entry": entry,
                    "Stop": stop,
                    "Target": trader.target_style or "-",
                }
            ),
        )
