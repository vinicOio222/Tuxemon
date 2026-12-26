"""Reward multiplier policy for the Tuxemon Dynamic Difficulty Adjustment (DDA).

The policy maps the player's recent performance to experience and money
multipliers. It runs once per completed battle, and its result applies only to
the next battle. The state is serialized into a game variable so it is kept
with the save; missing or invalid data falls back to neutral multipliers.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tuxemon.dda.types import STATE_VERSION

if TYPE_CHECKING:
    from tuxemon.dda.knowledge import RewardBoundSettings, RewardSettings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RewardMultipliers:
    """Multipliers applied to rewards in one battle; 1.0 is neutral."""

    experience: float = 1.0
    money: float = 1.0


# Neutral multipliers with no effect on rewards
NEUTRAL_MULTIPLIERS = RewardMultipliers()


@dataclass(frozen=True)
class RewardState:
    """Current multipliers and the performance scores of recent battles."""

    multipliers: RewardMultipliers = NEUTRAL_MULTIPLIERS
    scores: tuple[float, ...] = ()


def performance_to_score(performance: float) -> float:
    """Map fuzzy performance in [0, 1] to a score in [-1, 1].

    A performance of 0.5 is neutral; above it the player is dominating, which
    lowers future rewards.
    """
    return _clamp(2.0 * performance - 1.0, -1.0, 1.0)


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _plan_multiplier(
    current: float,
    scores: tuple[float, ...],
    bounds: RewardBoundSettings,
    settings: RewardSettings,
) -> tuple[float, str]:
    """Return the next multiplier and a description of how it was chosen."""
    if len(scores) < settings.min_battles:
        return (
            current,
            f"waiting for {settings.min_battles} completed battles, "
            f"have {len(scores)}",
        )

    mean_score = sum(scores) / len(scores)
    if abs(mean_score) <= settings.deadband:
        return (
            current,
            f"mean score {mean_score:+.3f} inside deadband "
            f"+/-{settings.deadband}",
        )

    # Determine how far the mean score is outside the deadband.
    excess = (
        mean_score - settings.deadband
        if mean_score > 0
        else mean_score + settings.deadband
    )
    desired = _clamp(
        1.0 - settings.gain * excess, bounds.minimum, bounds.maximum
    )
    # Move only a fraction of the distance to the target, capped by max_step,
    # so one battle never jumps straight to the bound.
    step = _clamp(
        settings.step_fraction * (desired - current),
        -settings.max_step,
        settings.max_step,
    )
    new = round(_clamp(current + step, bounds.minimum, bounds.maximum), 4)
    return (
        new,
        f"mean score {mean_score:+.3f}, excess {excess:+.3f}, "
        f"desired {desired:.4f}, step {step:+.4f} "
        f"(fraction {settings.step_fraction}, max +/-{settings.max_step})",
    )


def record_battle(
    state: RewardState, score: float, settings: RewardSettings
) -> RewardState:
    """Add a completed battle's score and compute the next multipliers."""
    # Keep only the most recent `window` scores.
    scores = (*state.scores, score)[-settings.window :]
    current = state.multipliers

    logger.info(
        "DDA battle score %+.3f; history %s",
        score,
        [round(value, 3) for value in scores],
    )
    experience, experience_reason = _plan_multiplier(
        current.experience, scores, settings.experience, settings
    )
    money, money_reason = _plan_multiplier(
        current.money, scores, settings.money, settings
    )
    logger.info(
        "DDA experience multiplier %.4f -> %.4f: %s",
        current.experience,
        experience,
        experience_reason,
    )
    logger.info(
        "DDA money multiplier %.4f -> %.4f: %s",
        current.money,
        money,
        money_reason,
    )
    return RewardState(RewardMultipliers(experience, money), scores)


def dump_reward_state(state: RewardState) -> str:
    return json.dumps(
        {
            "version": STATE_VERSION,
            "experience": state.multipliers.experience,
            "money": state.multipliers.money,
            "scores": list(state.scores),
        },
        sort_keys=True,
    )


def _finite_float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a number, got {value!r}")
    if not math.isfinite(value):
        raise ValueError("Expected a finite number")
    return float(value)


def load_reward_state(raw: Any, settings: RewardSettings) -> RewardState:
    """Restore the saved state, clamping it to the configured bounds.

    A missing or invalid value yields neutral multipliers and no history.
    """
    if raw is None:
        return RewardState()
    try:
        if not isinstance(raw, str):
            raise ValueError("Reward state must be a string")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            raise ValueError("Unsupported reward state version")
        experience = _finite_float(data["experience"])
        money = _finite_float(data["money"])
        scores = tuple(_finite_float(score) for score in data["scores"])
        if any(not -1.0 <= score <= 1.0 for score in scores):
            raise ValueError("Performance score outside [-1, 1]")
    except (KeyError, TypeError, ValueError) as error:
        logger.warning(
            "Invalid DDA reward state, using neutral multipliers: %s", error
        )
        return RewardState()

    return RewardState(
        RewardMultipliers(
            experience=_clamp(
                experience,
                settings.experience.minimum,
                settings.experience.maximum,
            ),
            money=_clamp(
                money, settings.money.minimum, settings.money.maximum
            ),
        ),
        scores[-settings.window :],
    )
