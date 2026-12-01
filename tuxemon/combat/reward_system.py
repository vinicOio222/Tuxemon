# SPDX-License-Identifier: GPL-3.0
# Copyright (c) 2014-2026 William Edwards <shadowapex@gmail.com>, Benjamin Bean <superman2k5@gmail.com>
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tuxemon.combat.combat_context import CombatType
from tuxemon.combat.experience_strategies import (
    ExperienceAward,
    calculate_experience,
)
from tuxemon.combat.money_strategies import calculate_money, get_money_method
from tuxemon.database.rules import config_monster
from tuxemon.dda.policy import NEUTRAL_MULTIPLIERS
from tuxemon.locale.locale import T
from tuxemon.monster.stats import BasicStats

if TYPE_CHECKING:
    from collections.abc import Iterable

    from tuxemon.combat.damage_tracker import DamageTracker
    from tuxemon.combat.money_strategies import MoneyMethod
    from tuxemon.dda.policy import RewardMultipliers
    from tuxemon.entity.npc import NPC
    from tuxemon.monster.monster import Monster
    from tuxemon.session import Session

logger = logging.getLogger(__name__)


def scale_reward(value: int, multiplier: float) -> int:
    """Scale a positive reward, keeping it at least 1 when it was positive."""
    if value <= 0 or multiplier == 1.0:
        return value
    return max(1, round(value * multiplier))


def scale_award(award: ExperienceAward, multiplier: float) -> ExperienceAward:
    if multiplier == 1.0:
        return award
    return award._replace(
        participant=scale_reward(award.participant, multiplier),
        non_participant=scale_reward(award.non_participant, multiplier),
        holder=scale_reward(award.holder, multiplier),
    )


@dataclass
class RewardDataEntry:
    winner: Monster
    experience: int
    levels_gained: int = 0
    bond_milestones_crossed: set[int] = field(default_factory=set)
    total_experience: int = 0
    moves: list[str] = field(default_factory=list)
    """Techniques this specific monster learned by levelling up."""


@dataclass(frozen=True)
class RewardAdjustment:
    """One reward value after the DDA multiplier, for telemetry."""

    kind: str
    """Either ``experience`` or ``money``."""
    recipient: str
    base: int
    multiplier: float
    final: int


@dataclass
class RewardData:
    winners: list[RewardDataEntry]
    messages: list[str]
    moves: list[str]
    """Techniques learned by all the winners, regardless of who learned them.
    Use RewardDataEntry.moves when the learner needs to be identified."""
    update: bool
    prize: int
    adjustments: list[RewardAdjustment] = field(default_factory=list)
    """Every value that received a multiplier, in award order."""


class RewardSystem:
    def __init__(
        self,
        session: Session,
        combat_type: CombatType,
        calculator: RewardCalculator,
        multipliers: RewardMultipliers | None = None,
    ) -> None:
        self.session = session
        self.combat_type = combat_type
        self.calculator = calculator
        if multipliers is not None:
            self.calculator.multipliers = multipliers

    def apply_penalties(self, monster: Monster) -> None:
        """Applies defeat-related penalties to the specified monster."""
        monster.current_hp = 0
        owner = monster.get_owner()
        if owner.bag.find_item("friendship_scroll"):
            monster.bond_handler.apply_bond_modifier("fainted")

    def award_rewards(
        self, loser: Monster, winners: set[Monster] | None = None
    ) -> RewardData:
        """Calculate and distribute rewards to winners."""
        if winners is None:
            winners = self.calculator.get_attackers(loser)

        rewards_data = RewardData([], [], [], False, 0)

        if not winners:
            return rewards_data

        # Handle non-participants
        self.calculator.calculate_non_participant_rewards(loser, winners)

        # The purse is calculated exactly once per defeat. How the
        # participants affect it is up to the campaign's money method.
        if self.combat_type == CombatType.TRAINER:
            rewards_data.prize = self.calculator.calculate_prize(
                loser, winners, get_money_method(self.session)
            )

        # Handle winners
        for winner in winners:
            if winner.owner and winner.owner.is_player:
                if winner.is_fainted:
                    continue
                entry = self.calculator.calculate_winner_entry(loser, winner)
                rewards_data.winners.append(entry)

                self.calculator.update_moves_and_messages(
                    winner, entry, rewards_data
                )

                rewards_data.update = True

        rewards_data.adjustments = self.calculator.take_adjustments()
        return rewards_data


class RewardCalculator:
    def __init__(self, damage_map: DamageTracker):
        self.damage_map = damage_map
        self.multipliers: RewardMultipliers = NEUTRAL_MULTIPLIERS
        self._adjustments: list[RewardAdjustment] = []

    def get_attackers(self, loser: Monster) -> set[Monster]:
        return self.damage_map.get_attackers(loser)

    def take_adjustments(self) -> list[RewardAdjustment]:
        """Return the adjustments recorded since the last call and reset them."""
        adjustments, self._adjustments = self._adjustments, []
        return adjustments

    def _record_adjustment(
        self, kind: str, recipient: str, base: int, final: int
    ) -> None:
        multiplier = (
            self.multipliers.experience
            if kind == "experience"
            else self.multipliers.money
        )
        self._adjustments.append(
            RewardAdjustment(kind, recipient, base, multiplier, final)
        )

    def calculate_non_participant_rewards(
        self, loser: Monster, winners: set[Monster]
    ) -> None:
        """Distribute experience to non-participating monsters in the party.

        The reward method is resolved per winner, so the payout must not
        depend on which winner happens to come first out of the set. Every
        owning party is credited, with the best payout any of its winners
        earned.
        """
        awards: dict[NPC, tuple[ExperienceAward, ExperienceAward]] = {}
        for winner in winners:
            owner = winner.owner
            if owner is None:
                continue
            base = calculate_experience(loser, winner, self.damage_map)
            award = scale_award(base, self.multipliers.experience)
            previous = awards.get(owner)
            if previous is None or (
                award.non_participant,
                award.holder,
            ) > (
                previous[1].non_participant,
                previous[1].holder,
            ):
                awards[owner] = (base, award)

        for owner, (base, award) in awards.items():
            non_participants = set(owner.party.alive) - winners
            for non_participant in non_participants:
                is_holder = non_participant in award.holders
                base_exp = base.holder if is_holder else base.non_participant
                final_exp = (
                    award.holder if is_holder else award.non_participant
                )
                self._record_adjustment(
                    "experience",
                    non_participant.slug,
                    base_exp,
                    final_exp,
                )
                non_participant.give_experience(final_exp)

    def calculate_prize(
        self,
        loser: Monster,
        participants: Iterable[Monster],
        method: MoneyMethod,
    ) -> int:
        """
        Calculate the purse paid out for defeating the loser.
        """
        base = calculate_money(loser, participants, method)
        final = scale_reward(base, self.multipliers.money)
        self._record_adjustment("money", "purse", base, final)
        return final

    def calculate_winner_entry(
        self, loser: Monster, winner: Monster
    ) -> RewardDataEntry:
        """
        Calculate rewards for a single winning monster against a defeated loser.
        """
        base = calculate_experience(loser, winner, self.damage_map)
        award = scale_award(base, self.multipliers.experience)
        is_holder = winner in award.holders
        base_exp = base.holder if is_holder else base.participant
        awarded_exp = award.holder if is_holder else award.participant
        self._record_adjustment(
            "experience", winner.slug, base_exp, awarded_exp
        )

        calculate_tps(winner, loser)
        known_moves = {move.slug for move in winner.moves.get_moves()}
        levels = winner.give_experience(awarded_exp)
        # techniques already known are skipped when levelling up, so only
        # report the ones the monster didn't have before
        new_moves = [
            move.slug
            for move in winner.moves.get_moves()
            if move.slug not in known_moves
        ]
        crossed = winner.bond_handler.apply_bond_modifier("win_battle")
        return RewardDataEntry(
            winner=winner,
            experience=awarded_exp,
            levels_gained=levels,
            bond_milestones_crossed=crossed,
            total_experience=winner.total_experience,
            moves=new_moves,
        )

    def update_moves_and_messages(
        self, winner: Monster, entry: RewardDataEntry, rewards_data: RewardData
    ) -> None:
        """Update moves and add messages for a winner."""
        if entry.moves:
            rewards_data.moves.extend(entry.moves)

        rewards_data.messages.append(
            T.format(
                "combat_gain_exp",
                {"name": winner.name, "xp": entry.experience},
            )
        )


class TrainerRewardCalculator(RewardCalculator):
    def calculate_winner_entry(
        self, loser: Monster, winner: Monster
    ) -> RewardDataEntry:
        entry = super().calculate_winner_entry(loser, winner)
        return entry


class WildRewardCalculator(RewardCalculator):
    def calculate_winner_entry(
        self, loser: Monster, winner: Monster
    ) -> RewardDataEntry:
        entry = super().calculate_winner_entry(loser, winner)
        return entry


class HordeRewardCalculator(RewardCalculator):
    def calculate_winner_entry(
        self, loser: Monster, winner: Monster
    ) -> RewardDataEntry:
        entry = super().calculate_winner_entry(loser, winner)
        return entry


def calculate_tps(
    winner: Monster,
    loser: Monster,
    tp_gain: int = config_monster.default_tp_gain,
) -> list[tuple[str, int]]:
    """
    Compares winner's stats to loser's.
    Awards training points to the winner for each stat where the opponent's value is higher.
    Returns a list of (stat_name, tp_gain) tuples.
    """
    awarded_stats = []

    logger.debug(
        f"Calculating TP for winner '{winner.name}' vs loser '{loser.name}'"
    )

    for stat_name in BasicStats.names():
        w_val = getattr(winner.base_stats, stat_name)
        l_val = getattr(loser.base_stats, stat_name)

        if l_val > w_val:
            logger.debug(
                f"Awarding {tp_gain} TP for '{stat_name}' (loser: {l_val} > winner: {w_val})"
            )
            winner.give_tps(stat_name, tp_gain)
            awarded_stats.append((stat_name, tp_gain))

    return awarded_stats
