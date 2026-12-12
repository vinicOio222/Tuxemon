"""Mamdani fuzzy inference for normalized battle indicators."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from typing import TYPE_CHECKING

from tuxemon.dda.indicators import CombatIndicators
from tuxemon.dda.types import FuzzyTerms

if TYPE_CHECKING:
    from tuxemon.dda.knowledge import FuzzySettings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FuzzyResult:
    """Performance estimate and details that explain the inference."""

    performance: float | None
    memberships: dict[str, float]
    activated_rules: tuple[str, ...]
    unavailable_reason: str | None = None


@dataclass(frozen=True)
class FuzzyRule:
    """A rule loaded from the campaign's DDA configuration."""

    name: str
    player: FuzzyTerms
    opponent: FuzzyTerms
    performance: FuzzyTerms


def is_unit_value(value: float) -> bool:
    """Return True for a finite real number in [0, 1]; bools are rejected."""

    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and isfinite(value)
        and 0.0 <= value <= 1.0
    )


def membership(term: FuzzyTerms, value: float) -> float:
    """Return a low, moderate, or high membership degree for [0, 1]."""

    if not isinstance(term, FuzzyTerms):
        raise ValueError(f"Unknown fuzzy term: {term!r}")
    if not is_unit_value(value):
        raise ValueError(
            "Membership input must be finite and between 0 and 1."
        )

    if term is FuzzyTerms.LOW:
        return max(0.0, 1.0 - 2.0 * value)
    if term is FuzzyTerms.MODERATE:
        return max(0.0, 1.0 - abs(2.0 * value - 1.0))
    return max(0.0, 2.0 * value - 1.0)


def output_membership(term: FuzzyTerms, value: float) -> float:
    """Return the defuzzification degree for a performance output term.

    Low and high are full at the extremes and fall off by 0.2 around the
    midpoint, so the centroid can reach the ends of the performance scale.
    """

    if term is FuzzyTerms.LOW:
        return min(1.0, max(0.0, (0.4 - value) / 0.2))
    if term is FuzzyTerms.MODERATE:
        return max(0.0, 1.0 - abs(value - 0.5) / 0.2)
    return min(1.0, max(0.0, (value - 0.6) / 0.2))


class MamdaniFuzzyMachine:
    """Estimate player performance without changing the battle.

    The machine uses the Mamdani fuzzy inference method to estimate the player's
    performance based on the provided combat indicators and the configured rules.
    
    The inference flow follows the Mamdani method:
      1. **Fuzzification**: Convert crisp input values into fuzzy membership degrees.
      2. **Rule evaluation**: Apply the fuzzy rules to compute the output fuzzy sets.
      3. **Aggregation**: Combine the output fuzzy sets from all rules.
      4. **Defuzzification**: Compute a crisp performance estimate from the aggregated fuzzy set.
    """

    def __init__(
        self, rules: Iterable[FuzzyRule], centroid_steps: int
    ) -> None:
        self.rules = tuple(rules)
        if not self.rules:
            raise ValueError("At least one fuzzy rule must be provided.")
        if type(centroid_steps) is not int or centroid_steps < 1:
            raise ValueError("Centroid steps must be a positive integer.")
        self.centroid_steps = centroid_steps

        rule_names: set[str] = set()
        for rule in self.rules:
            if not isinstance(rule, FuzzyRule):
                raise TypeError("Rules must be FuzzyRule instances.")
            if (
                not isinstance(rule.name, str)
                or not rule.name.strip()
                or rule.name in rule_names
            ):
                raise ValueError("Rule names must be non-empty and unique.")
            if not isinstance(rule.player, FuzzyTerms):
                raise ValueError(f"Invalid player term: {rule.player!r}")
            if not isinstance(rule.opponent, FuzzyTerms):
                raise ValueError(f"Invalid opponent term: {rule.opponent!r}")
            if not isinstance(rule.performance, FuzzyTerms):
                raise ValueError(
                    f"Invalid performance term: {rule.performance!r}"
                )
            rule_names.add(rule.name)

    @classmethod
    def from_settings(cls, settings: FuzzySettings) -> MamdaniFuzzyMachine:
        """Create a machine using the validated rules from dda.yaml."""

        rules = (
            FuzzyRule(
                name=rule.name,
                player=rule.player,
                opponent=rule.opponent,
                performance=rule.performance,
            )
            for rule in settings.rules
        )
        return cls(rules, centroid_steps=settings.centroid_steps)

    @staticmethod
    def fuzzify(strength: float) -> dict[FuzzyTerms, float]:
        """Return the low, moderate, and high membership degrees of a strength."""

        return {term: membership(term, strength) for term in FuzzyTerms}

    def evaluate_rules(
        self, strength_memberships: dict[str, dict[FuzzyTerms, float]]
    ) -> tuple[dict[FuzzyTerms, float], list[str]]:
        """Return one activation per output term and the names of fired rules.

        Each rule's antecedents are combined with min (fuzzy AND). Rules that
        share an output term are combined with max.
        """

        activations = {term: 0.0 for term in FuzzyTerms}
        fired: list[str] = []
        for rule in self.rules:
            activation = min(
                strength_memberships["player"][rule.player],
                strength_memberships["opponent"][rule.opponent],
            )
            if activation > 0.0:
                fired.append(rule.name)
                activations[rule.performance] = max(
                    activations[rule.performance], activation
                )
        return activations, fired

    @staticmethod
    def aggregate(
        activations: dict[FuzzyTerms, float], output_value: float
    ) -> float:
        """Return the aggregated output degree at output_value.

        Each activation clips its output set (min implication), and the clipped
        sets are combined with max.
        """

        return max(
            min(activations[term], output_membership(term, output_value))
            for term in FuzzyTerms
        )

    def defuzzify(self, activations: dict[FuzzyTerms, float]) -> float | None:
        """Return the centroid of the aggregated output, sampled at steps + 1 points.

        Returns None when the aggregated output has zero membership everywhere.
        """
        # Compute the centroid of the aggregated
        # output by sampling at discrete points.
        steps = self.centroid_steps
        numerator = 0.0
        denominator = 0.0
        
        # Sample the aggregated output at discrete points and accumulate
        # the weighted sum (numerator) and total degree (denominator).
        for step in range(steps + 1):
            output_value = step / steps
            degree = self.aggregate(activations, output_value)
            numerator += output_value * degree
            denominator += degree
        if denominator == 0.0:
            return None
        return numerator / denominator

    def evaluate(self, indicators: CombatIndicators) -> FuzzyResult:
        """Fuzzify, apply configured rules, aggregate, and defuzzify."""

        if not isinstance(indicators, CombatIndicators):
            return FuzzyResult(
                performance=None,
                memberships={},
                activated_rules=(),
                unavailable_reason="Combat indicators are missing or invalid.",
            )

        values = {
            "player_health": indicators.player_health,
            "player_availability": indicators.player_availability,
            "opponent_health": indicators.opponent_health,
            "opponent_availability": indicators.opponent_availability,
        }
        
        # Validate that all indicator values
        # are within the expected range [0, 1].
        for name, value in values.items():
            if not is_unit_value(value):
                return FuzzyResult(
                    performance=None,
                    memberships={},
                    activated_rules=(),
                    unavailable_reason=(
                        f"Combat indicator {name!r} must be finite and "
                        "between 0 and 1."
                    ),
                )

        # Initial model assumption: health and availability have equal weight.
        player_strength = (
            values["player_health"] + values["player_availability"]
        ) / 2.0
        opponent_strength = (
            values["opponent_health"] + values["opponent_availability"]
        ) / 2.0

        # Fuzzification: degrees for each indicator and each side's strength.
        memberships: dict[str, float] = {}
        for name, value in values.items():
            for term in FuzzyTerms:
                memberships[f"{name}.{term.value}"] = membership(term, value)
        strength_memberships = {
            "player": self.fuzzify(player_strength),
            "opponent": self.fuzzify(opponent_strength),
        }
        for side, degrees in strength_memberships.items():
            for term, degree in degrees.items():
                memberships[f"{side}_strength.{term.value}"] = degree

        # Rule evaluation: one activation per performance term.
        output_activations, activated_rules = self.evaluate_rules(
            strength_memberships
        )
        for term, activation in output_activations.items():
            memberships[f"performance.{term.value}"] = activation

        logger.info(
            "Fuzzy rules fired: %s; output activations: %s",
            activated_rules or "none",
            {
                term.value: round(activation, 3)
                for term, activation in output_activations.items()
            },
        )

        if not activated_rules:
            return FuzzyResult(
                performance=None,
                memberships=memberships,
                activated_rules=(),
                unavailable_reason="No fuzzy rules were activated.",
            )

        # Aggregation and defuzzification (sampled centroid).
        performance = self.defuzzify(output_activations)
        if performance is None:
            return FuzzyResult(
                performance=None,
                memberships=memberships,
                activated_rules=tuple(activated_rules),
                unavailable_reason="Aggregated output has zero membership.",
            )

        logger.info(
            "Fuzzy performance: %.4f (player strength %.3f, opponent strength %.3f)",
            performance,
            player_strength,
            opponent_strength,
        )
        return FuzzyResult(
            performance=performance,
            memberships=memberships,
            activated_rules=tuple(activated_rules),
        )
