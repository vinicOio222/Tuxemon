"""Battle-local DDA cycle: analyze decision snapshots and adapt rewards.

The controller owns the adaptation cycle. Each decision snapshot is analyzed
by the fuzzy machine, and the last performance estimate of a battle feeds the
reward policy once the battle ends. Applying the multipliers is left to the
reward system, which only receives their values.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any

from tuxemon.dda.fuzzy import MamdaniFuzzyMachine
from tuxemon.dda.knowledge import DDASettings
from tuxemon.dda.player_model import PlayerModel
from tuxemon.dda.policy import (
    RewardState,
    performance_to_score,
    record_battle,
)
from tuxemon.dda.telemetry import TelemetryRecorder
from tuxemon.dda.types import (
    DDAAnalysisMode,
    OutcomesType,
    SnapshotPhase,
    TelemetryEventType,
)

logger = logging.getLogger(__name__)


class DDAController:
    """Analyze the current decision snapshot at most once per turn.

    Observations are emitted as `dda_analysis` events with the following fields:
      - `mode`: Configured mode, `observation` or `active`.
      - `config_version`: DDA schema version used for inference.
      - `indicators`: Current combat indicators, or `None` if unavailable.
      - `memberships`: Fuzzy membership degrees, or empty when unavailable.
      - `activated_rules`: Names of activated rules, or empty when unavailable.
      - `performance`: Estimated player performance in [0, 1], or `None` when unavailable.
      - `unavailable_reason`: Reason when indicators or performance are unavailable.
    """

    def __init__(
        self,
        settings: DDASettings,
        player_model: PlayerModel,
        recorder: TelemetryRecorder,
        reward_state: RewardState | None = None,
    ) -> None:
        if (
            not settings.enabled
            or settings.mode
            not in (
                DDAAnalysisMode.OBSERVATION,
                DDAAnalysisMode.ACTIVE,
            )
            or settings.fuzzy is None
        ):
            raise ValueError("Enabled observation settings are required.")

        self._machine = MamdaniFuzzyMachine.from_settings(settings.fuzzy)
        self._config_version = settings.version
        self._mode = settings.mode
        # Rewards adapt only in active mode; observation never changes them.
        self._rewards = (
            settings.rewards
            if settings.mode == DDAAnalysisMode.ACTIVE
            else None
        )
        self._reward_state = reward_state or RewardState()
        self._battle_performance: float | None = None
        self._player_model = player_model
        self._recorder = recorder
        self._last_turn = 0
        self._closed = False

    @property
    def reward_state(self) -> RewardState:
        """Multipliers and score history; neutral until the battle ends."""
        return self._reward_state

    def finish_battle(self, outcome: str) -> RewardState | None:
        """Fold the battle's last decision performance into the reward history.

        Returns the new state, or None when the battle does not adapt rewards.
        Only completed wins and losses count, and each battle is counted once.
        """
        performance = self._battle_performance
        self._battle_performance = None
        if self._rewards is None or performance is None:
            return None
        if outcome not in (OutcomesType.WIN.value, OutcomesType.LOSS.value):
            return None
        self._reward_state = record_battle(
            self._reward_state,
            performance_to_score(performance),
            self._rewards,
        )
        return self._reward_state

    def analyze(self, turn: int, snapshot_recorded: bool) -> None:
        """Analyze the current decision snapshot for the given turn."""

        # Skip analysis if the controller is closed or
        # the turn is not newer than the last analyzed turn.
        if self._closed or turn <= self._last_turn:
            return
        self._last_turn = turn

        indicators = self._player_model.get_indicators()
        current = indicators.current

        if current is not None and snapshot_recorded:
            if (
                current.battle_id != self._recorder.battle_id
                or current.turns != turn
                or current.health_phase != SnapshotPhase.DECISION
            ):
                reason = "Decision indicators are stale or belong to another battle."
            else:
                result = self._machine.evaluate(current.combat)
                if result.performance is not None:
                    self._battle_performance = result.performance
                self._record_analysis(
                    turn,
                    indicators=asdict(current.combat),
                    memberships=result.memberships,
                    activated_rules=list(result.activated_rules),
                    performance=result.performance,
                    unavailable_reason=result.unavailable_reason,
                )
                return

        # Analysis could not run: explain why.
        if not snapshot_recorded:
            reason = "Decision snapshot recording failed."
        elif current is None:
            reason = (
                indicators.unavailable_reason or "Decision indicators missing."
            )
        self._record_analysis(turn, unavailable_reason=reason)

    def _record_analysis(
        self,
        turn: int,
        *,
        indicators: dict[str, Any] | None = None,
        memberships: dict[str, float] | None = None,
        activated_rules: list[str] | None = None,
        performance: float | None = None,
        unavailable_reason: str | None = None,
    ) -> None:
        data = {
            "mode": self._mode.value,
            "config_version": self._config_version,
            "indicators": indicators,
            "memberships": memberships or {},
            "activated_rules": activated_rules or [],
            "performance": performance,
            "unavailable_reason": unavailable_reason,
        }
        self._recorder.record(TelemetryEventType.DDA_ANALYSIS, turn, data)
        logger.info("DDA analysis: %s", data)

    def close(self) -> None:
        self._closed = True
