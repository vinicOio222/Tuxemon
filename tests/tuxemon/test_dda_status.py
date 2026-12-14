from types import SimpleNamespace
from unittest.mock import MagicMock

import pygame
import pytest
from babel.messages.pofile import read_po
from pygame_menu.sound import Sound

from tuxemon.dda.knowledge import load_dda_settings
from tuxemon.dda.policy import RewardMultipliers, RewardState, dump_reward_state
from tuxemon.dda.types import (
    DDA_CAMPAIGN_VARIABLE,
    DDA_REWARD_STATE_VARIABLE,
    DDA_VARIABLE,
    DDAAnalysisMode,
)
from tuxemon.game_variables import PlayerVariablesManager
from tuxemon.scaling import DefaultScaling
from tuxemon.states.dda_status import DDAStatusState, reward_status
from tuxemon.world.manager import WorldMenuManager


@pytest.mark.parametrize(
    ("multipliers", "scores", "expected"),
    [
        pytest.param(RewardMultipliers(), (), "menu_dda_collecting", id="new"),
        pytest.param(
            RewardMultipliers(), (0.0,) * 3, "menu_dda_normal", id="neutral"
        ),
        pytest.param(
            RewardMultipliers(0.75, 0.5),
            (0.5,) * 3,
            "menu_dda_reduced",
            id="reduced",
        ),
        pytest.param(
            RewardMultipliers(1.2, 1.2),
            (-0.5,) * 3,
            "menu_dda_increased",
            id="increased",
        ),
        pytest.param(
            RewardMultipliers(0.75, 1.2),
            (0.5,) * 3,
            "menu_dda_adjusted",
            id="mixed",
        ),
    ],
)
def test_reward_status_uses_saved_multipliers(
    multipliers: RewardMultipliers, scores: tuple[float, ...], expected: str
) -> None:
    saved = RewardState(multipliers, scores)
    variables = PlayerVariablesManager(
        {
            DDA_VARIABLE: True,
            DDA_CAMPAIGN_VARIABLE: "tuxemon",
            DDA_REWARD_STATE_VARIABLE: dump_reward_state(saved),
        }
    )
    assert reward_status(variables) == (expected, saved)


def test_disabled_and_missing_campaign(caplog: pytest.LogCaptureFixture) -> None:
    assert reward_status(PlayerVariablesManager()) == (
        "menu_dda_inactive",
        None,
    )
    assert reward_status(PlayerVariablesManager({DDA_VARIABLE: True})) == (
        "menu_dda_unavailable",
        None,
    )
    assert "campaign is missing" in caplog.text


def test_observation_mode_does_not_show_saved_multipliers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = load_dda_settings("tuxemon")
    observation = settings.model_copy(
        update={"mode": DDAAnalysisMode.OBSERVATION}
    )
    monkeypatch.setattr(
        "tuxemon.states.dda_status.load_dda_settings",
        lambda _: observation,
    )
    variables = PlayerVariablesManager(
        {DDA_VARIABLE: True, DDA_CAMPAIGN_VARIABLE: "tuxemon"}
    )
    assert reward_status(variables) == ("menu_dda_inactive", None)


def test_menu_opens_adaptation_for_current_player() -> None:
    client = MagicMock()
    manager = WorldMenuManager(client)
    manager.set_menu_renderer(MagicMock())
    player = MagicMock()
    player.monsters = []
    player.items = []
    player.mission_controller.get_missions_with_met_prerequisites.return_value = (
        []
    )

    items = manager.build_current_menu_items(player)
    item = next(item for item in items if item.key == "menu_dda_status")
    item.callback()
    client.push_state.assert_called_once_with(
        "DDAStatusState", character=player
    )


@pytest.mark.parametrize(
    "resolution",
    [
        pytest.param((256, 144), id="native"),
        pytest.param((800, 600), id="large"),
    ],
)
def test_panel_renders_percentages_and_back_button(
    monkeypatch: pytest.MonkeyPatch, resolution: tuple[int, int]
) -> None:
    from tuxemon.constants.paths import mods_folder

    translation_path = (
        mods_folder / "tuxemon" / "l18n" / "pt_BR" / "LC_MESSAGES" / "base.po"
    )
    with translation_path.open(encoding="utf-8") as file:
        catalog = read_po(file)

    def translate(key: str) -> str:
        entry = catalog.get(key)
        return str(entry.string) if entry and entry.string else key

    monkeypatch.setattr("tuxemon.menu.menu.get_sound_engine", lambda *_: Sound())
    monkeypatch.setattr(
        "tuxemon.states.dda_status.T.translate", translate
    )
    client = MagicMock()
    client.context = SimpleNamespace(
        resolution=resolution, scaling=DefaultScaling(1)
    )
    character = MagicMock()
    character.game_variables = PlayerVariablesManager(
        {
            DDA_VARIABLE: True,
            DDA_CAMPAIGN_VARIABLE: "tuxemon",
            DDA_REWARD_STATE_VARIABLE: dump_reward_state(
                RewardState(RewardMultipliers(0.75, 0.5), (0.5,) * 3)
            ),
        }
    )
    panel = DDAStatusState(client, character)
    titles = [widget.get_title() for widget in panel.menu.get_widgets()]
    assert "[-] Recompensas reduzidas" in titles
    assert "Porcentagem da recompensa normal:" in titles
    assert "Experiência: 75%" in titles
    assert "Dinheiro: 50%" in titles
    assert translate("menu_dda_next_battle") in titles
    assert "Voltar" in titles
    assert panel.menu.get_selected_widget().get_title() == "Voltar"
    panel.menu.draw(pygame.Surface(resolution))
