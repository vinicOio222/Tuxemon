from __future__ import annotations

import json

import pytest

from tuxemon.combat.reward_system import scale_reward
from tuxemon.dda.knowledge import RewardBoundSettings, RewardSettings
from tuxemon.dda.policy import (
    NEUTRAL_MULTIPLIERS,
    RewardMultipliers,
    RewardState,
    _plan_multiplier,
    dump_reward_state,
    load_reward_state,
    performance_to_score,
    record_battle,
)


def make_settings(**overrides: object) -> RewardSettings:
    values: dict[str, object] = {
        "experience": RewardBoundSettings(minimum=0.8, maximum=1.2),
        "money": RewardBoundSettings(minimum=0.8, maximum=1.2),
        "window": 5,
        "min_battles": 3,
        "deadband": 0.15,
        "gain": 0.5,
        "max_step": 0.05,
    }
    values.update(overrides)
    return RewardSettings.model_validate(values)


@pytest.mark.parametrize(
    ("performance", "score"),
    [
        pytest.param(0.0, -1.0, id="struggling_player"),
        pytest.param(0.5, 0.0, id="neutral_performance"),
        pytest.param(0.75, 0.5, id="dominant_player"),
        pytest.param(1.0, 1.0, id="fully_dominant"),
    ],
)
def test_performance_maps_to_score(performance: float, score: float) -> None:
    assert performance_to_score(performance) == pytest.approx(score)


def test_dominant_performance_lowers_rewards() -> None:
    bounds = make_settings().experience
    settings = make_settings()
    dominant = performance_to_score(0.9)

    assert _plan_multiplier(1.0, (dominant,) * 3, bounds, settings)[0] < 1.0


def test_holds_until_enough_battles_and_inside_deadband() -> None:
    bounds = make_settings().experience
    settings = make_settings()
    assert _plan_multiplier(1.0, (0.9, 0.9), bounds, settings)[0] == 1.0
    assert _plan_multiplier(1.0, (0.1, 0.1, 0.1), bounds, settings)[0] == 1.0


def test_dominant_player_gets_smaller_rewards_with_limited_step() -> None:
    settings = make_settings()
    bounds = settings.experience
    result = _plan_multiplier(1.0, (0.9, 0.9, 0.9), bounds, settings)[0]
    assert result == pytest.approx(0.96)


def test_wins_lower_rewards_gradually_not_to_the_bound() -> None:
    settings = make_settings(max_step=0.25, gain=2.0, deadband=0.05)
    bounds = RewardBoundSettings(minimum=0.3, maximum=1.2)
    result = _plan_multiplier(1.0, (0.4, 0.4, 0.4), bounds, settings)[0]
    assert result == pytest.approx(0.86)


def test_one_loss_among_wins_only_partly_lowers_rewards() -> None:
    settings = make_settings(max_step=0.25, gain=2.0, deadband=0.05)
    bounds = RewardBoundSettings(minimum=0.3, maximum=1.2)
    result = _plan_multiplier(1.0, (0.4, 0.4, -0.4), bounds, settings)[0]
    assert result == pytest.approx(0.9667, abs=1e-4)


def test_struggling_player_gets_larger_rewards_clamped_to_bounds() -> None:
    settings = make_settings(max_step=0.5)
    bounds = RewardBoundSettings(minimum=0.8, maximum=1.1)
    first = _plan_multiplier(1.0, (-1.0, -1.0, -1.0), bounds, settings)[0]
    assert first == pytest.approx(1.02)

    current = 1.0
    for _ in range(50):
        current = _plan_multiplier(current, (-1.0,) * 3, bounds, settings)[0]
    assert current == pytest.approx(1.1, abs=1e-3)


def test_record_battle_keeps_only_the_window() -> None:
    settings = make_settings(window=3, min_battles=3)
    state = RewardState()
    for score in (0.0, 0.0, 0.0, 0.0):
        state = record_battle(state, score, settings)
    assert state.scores == (0.0, 0.0, 0.0)


def test_round_trip_restores_state() -> None:
    settings = make_settings()
    state = RewardState(RewardMultipliers(experience=0.9, money=1.05), (0.3,))
    restored = load_reward_state(dump_reward_state(state), settings)
    assert restored == state


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(None, id="missing"),
        pytest.param("not json", id="invalid_json"),
        pytest.param(
            json.dumps(
                {"version": 2, "experience": 1.0, "money": 1.0, "scores": []}
            ),
            id="wrong_version",
        ),
        pytest.param(
            json.dumps(
                {"version": 1, "experience": "x", "money": 1.0, "scores": []}
            ),
            id="non_numeric_multiplier",
        ),
        pytest.param(
            json.dumps(
                {"version": 1, "experience": 1.0, "money": 1.0, "scores": [2]}
            ),
            id="score_out_of_range",
        ),
    ],
)
def test_missing_or_invalid_state_is_neutral(raw: str | None) -> None:
    restored = load_reward_state(raw, make_settings())
    assert restored == RewardState()
    assert restored.multipliers == NEUTRAL_MULTIPLIERS


def test_loaded_multipliers_are_clamped_to_bounds() -> None:
    raw = json.dumps(
        {"version": 1, "experience": 5.0, "money": 0.1, "scores": []}
    )
    restored = load_reward_state(raw, make_settings())
    assert restored.multipliers == RewardMultipliers(experience=1.2, money=0.8)


def test_neutral_multiplier_leaves_reward_unchanged() -> None:
    assert scale_reward(37, 1.0) == 37


def test_scaled_positive_reward_never_drops_below_one() -> None:
    assert scale_reward(1, 0.8) == 1
    assert scale_reward(100, 1.2) == 120
    assert scale_reward(0, 1.2) == 0
