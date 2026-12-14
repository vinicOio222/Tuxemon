# SPDX-License-Identifier: GPL-3.0
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, ClassVar

from pygame_menu.locals import ALIGN_CENTER, POSITION_EAST
from pygame_menu.menu import Menu

from tuxemon.dda.knowledge import load_dda_settings
from tuxemon.dda.policy import RewardState, load_reward_state
from tuxemon.dda.types import (
    DDA_CAMPAIGN_VARIABLE,
    DDA_REWARD_STATE_VARIABLE,
    DDA_VARIABLE,
    DDAAnalysisMode,
)
from tuxemon.locale.locale import T
from tuxemon.menu.menu import PygameMenuState
from tuxemon.platform.const.graphics import BG_MISSIONS

if TYPE_CHECKING:
    from tuxemon.base_client import BaseClient
    from tuxemon.entity.npc import NPC
    from tuxemon.game_variables import ScopeVariablesManager

logger = logging.getLogger(__name__)


def reward_status(
    variables: ScopeVariablesManager,
) -> tuple[str, RewardState | None]:
    """Return a display status and the multipliers used by eligible battles."""
    if not variables.get(DDA_VARIABLE, False):
        return "menu_dda_inactive", None

    campaign = variables.get(DDA_CAMPAIGN_VARIABLE)
    if not isinstance(campaign, str) or not campaign:
        logger.warning("DDA disabled: campaign is missing from save")
        return "menu_dda_unavailable", None

    settings = load_dda_settings(campaign)
    if (
        not settings.enabled
        or settings.mode != DDAAnalysisMode.ACTIVE
        or settings.rewards is None
    ):
        return "menu_dda_inactive", None

    state = load_reward_state(
        variables.get(DDA_REWARD_STATE_VARIABLE), settings.rewards
    )
    if len(state.scores) < settings.rewards.min_battles:
        return "menu_dda_collecting", state

    values = (state.multipliers.experience, state.multipliers.money)
    if all(value == 1.0 for value in values):
        return "menu_dda_normal", state
    if all(value <= 1.0 for value in values):
        return "menu_dda_reduced", state
    if all(value >= 1.0 for value in values):
        return "menu_dda_increased", state
    return "menu_dda_adjusted", state


class DDAStatusState(PygameMenuState):
    """Display the reward multipliers for the next eligible battle."""

    name: ClassVar[str] = "DDAStatusState"

    def __init__(
        self, client: BaseClient, character: NPC, **kwargs: Any
    ) -> None:
        self.character = character
        width, height = client.context.resolution
        super().__init__(
            client=client,
            width=int(width * 0.8),
            height=int(height * 0.8),
            **kwargs,
        )
        theme = self._setup_theme(BG_MISSIONS)
        theme.scrollarea_position = POSITION_EAST
        theme.widget_alignment = ALIGN_CENTER
        self._menu_config["theme"] = theme
        self.initialize_items(self.menu)
        self.reset_theme()

    def initialize_items(self, menu: Menu) -> None:
        status, state = reward_status(self.character.game_variables)
        markers = {
            "menu_dda_inactive": "[--]",
            "menu_dda_unavailable": "[!]",
            "menu_dda_collecting": "[...]",
            "menu_dda_normal": "[=]",
            "menu_dda_reduced": "[-]",
            "menu_dda_increased": "[+]",
            "menu_dda_adjusted": "[~]",
        }
        menu.add.label(
            T.translate("menu_dda_status"),
            font_size=self.font_type.big,
        )
        menu.add.vertical_margin(10)
        menu.add.label(
            f"{markers[status]} {T.translate(status)}",
            font_size=self.font_type.small,
            wordwrap=True,
        )
        if state is not None:
            menu.add.label(
                T.translate("menu_dda_percent"),
                font_size=self.font_type.small,
                wordwrap=True,
            )
            for key, multiplier in (
                ("menu_dda_experience", state.multipliers.experience),
                ("menu_dda_money", state.multipliers.money),
            ):
                percent = f"{multiplier * 100:.2f}".rstrip("0").rstrip(".")
                menu.add.label(
                    f"{T.translate(key)}: {percent}%",
                    font_size=self.font_type.small,
                )
            menu.add.vertical_margin(10)
            menu.add.label(
                T.translate("menu_dda_next_battle"),
                font_size=self.font_type.small,
                wordwrap=True,
            )
        menu.add.vertical_margin(10)
        menu.add.button(T.translate("menu_back"), self.client.pop_state)
