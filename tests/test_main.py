"""Unit tests for the application entry point (spec 00 / 01 / 02 / 03 / 04 / 05 integration)."""
from __future__ import annotations

import json
from pathlib import Path

import pygame
import pytest
from loguru import logger

from dtd import audio
from dtd import game_config
from dtd import game_constants
from dtd import language
from dtd import main as app_main
from dtd import resource_loader
from dtd.errors import (
    MissingRequiredResourceError,
    NoResourcesFoundError,
    ResourceError,
    ResourceLoadError,
    UnsupportedResourceVersionError,
)
from dtd.game_config import GameConfig
from dtd.screens.base import ScreenAction


@pytest.fixture
def synthesized_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake game dir whose ``resources/`` tree holds one synthesized resource.

    Tests that let ``run()`` load resources for real must not scan the repo's
    actual ``resources/`` directory - the suite is hermetic (spec 00), so the
    result must not depend on whether real assets happen to be checked out.
    A single UTF-8 text file is the cheapest valid resource: no
    mixer or font decoding is involved, and the default config's empty
    theme/font values use the built-in defaults without ever querying the
    loader (spec 04), so one text file is all ``run()`` needs to get to a
    window.

    A synthesized ``themes/blue.json`` rides along so a test can persist
    it as the configured theme and watch a fresh screen resolve it
    through the real loader (spec 13: Testing - the Title screen picks
    up theme changes after the back transition).
    """
    project = tmp_path / "fake-project"
    resource = project / "resources/data/hermetic.txt"
    resource.parent.mkdir(parents=True)
    resource.write_text("synthesized for a hermetic test", encoding="utf-8")
    theme = project / "resources/themes/blue.json"
    theme.parent.mkdir(parents=True, exist_ok=True)
    theme.write_text(json.dumps({"foregroundSelected": "FF0000"}), encoding="utf-8")
    monkeypatch.setattr(resource_loader, "game_directory", lambda: project)
    return project


class TestRun:
    def test_should_open_window_and_exit_cleanly_on_quit_event(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Post a QUIT event on the first event pump so the (otherwise
        # infinite) skeletal loop terminates hermetically. The window size is
        # observed during the pump: run() releases the display before
        # returning, so it cannot be queried afterwards.
        first_pump = True
        observed: dict[str, object] = {}
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal first_pump
            if first_pump:
                first_pump = False
                observed["size"] = pygame.display.get_window_size()
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        exit_code = app_main.run()

        assert exit_code == 0
        # The window was created with the default (windowed) config.
        assert observed["size"] == (1280, 720)

    def test_should_exitCleanly_onEscapeKeydown_viaTitleScreenHandle(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Spec 08 stage 4: ESC is no longer handled by the main loop -
        # TitleScreen.handle() turns it into ScreenAction.QUIT, which the
        # loop honors by exiting.
        first_pump = True
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal first_pump
            if first_pump:
                first_pump = False
                pygame.event.post(
                    pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)
                )
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        assert app_main.run() == 0

    def test_should_invoke_updateAndDraw_on_the_currentScreen_eachFrame(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN a TitleScreen replacement that records the loop's calls
        # (spec 08: Integration with the main game loop):
        calls: list[str] = []
        real_title_screen = app_main.TitleScreen

        class RecordingTitleScreen(real_title_screen):
            def update(self, events):
                calls.append("update")
                super().update(events)

            def draw(self, surface):
                calls.append("draw")
                super().draw(surface)

        monkeypatch.setattr(app_main, "TitleScreen", RecordingTitleScreen)

        # AND a QUIT event posted on the SECOND pump, so at least one
        # complete frame (update + draw) runs before the loop exits:
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 2:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the loop drove the current screen's update() and draw():
        assert exit_code == 0
        assert calls == ["update", "draw", "update"]

    def test_should_flipDisplay_afterDrawingEachCompleteFrame(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN a spy on pygame.display.flip - drawing to the display
        # surface is invisible until it is presented (spec 04, as amended
        # during spec 08 stage 3):
        flip_count = 0
        real_flip = pygame.display.flip

        def flip_spy(*args, **kwargs):
            nonlocal flip_count
            flip_count += 1
            return real_flip(*args, **kwargs)

        monkeypatch.setattr(pygame.display, "flip", flip_spy)

        # AND a QUIT event posted on the SECOND pump, so exactly one
        # complete frame runs:
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 2:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the one complete frame was presented exactly once:
        assert exit_code == 0
        assert flip_count == 1

    def test_should_startTitleMusicOnStartupAndStopMusicOnLoopExit(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN spies on the AudioManager methods the screens and the
        # loop are supposed to call (spec 08: Title Screen audio /
        # Integration, as amended by spec 13 - each screen starts its
        # own music, the loop stops it):
        calls: list[str] = []
        real_play = audio.AudioManager.play_music_first_match
        real_stop = audio.AudioManager.stop_music

        def spy_play(self, ids):
            calls.append(f"play:{tuple(ids)}")
            return real_play(self, ids)

        def spy_stop(self):
            calls.append("stop")
            return real_stop(self)

        monkeypatch.setattr(audio.AudioManager, "play_music_first_match", spy_play)
        monkeypatch.setattr(audio.AudioManager, "stop_music", spy_stop)

        # AND a QUIT event posted on the first pump:
        first_pump = True
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal first_pump
            if first_pump:
                first_pump = False
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the TitleScreen constructor offered the title music
        # candidates in spec order, and the loop stopped the music on
        # exit. (No track resolves in this hermetic project, so the play
        # is a no-op - what is pinned here is the wiring, not the sound.)
        assert exit_code == 0
        assert calls == [
            f"play:{tuple(game_constants.TITLE_SCREEN_MUSIC_IDS)}",
            "stop",
        ]

    def test_should_buildFreshThemeFromConfig_beforeEachScreenInstantiation(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN spies recording every config load and Theme build, in
        # order (spec 08: Integration, as amended by spec 13 - a new
        # Theme is created from config before each screen is
        # instantiated):
        order: list[str] = []
        real_load = app_main.game_config.load_game_config

        def spy_load():
            order.append("config")
            return real_load()

        monkeypatch.setattr(app_main.game_config, "load_game_config", spy_load)

        real_theme = app_main.Theme

        def spy_theme(theme_value: str, font_value: str, loader) -> app_main.Theme:
            order.append("theme")
            return real_theme(theme_value, font_value, loader)

        monkeypatch.setattr(app_main, "Theme", spy_theme)

        # AND a TitleScreen that requests the Options transition on its
        # first handle() call (standing in for an Options-button click -
        # the button itself is pinned in test_title_screen.py):
        handle_calls = 0
        real_title_screen = app_main.TitleScreen

        class TransitioningTitleScreen(real_title_screen):
            def handle(self, events):
                nonlocal handle_calls
                handle_calls += 1
                if handle_calls == 1:
                    return ScreenAction.SHOW_OPTIONS_SCREEN
                return super().handle(events)

        monkeypatch.setattr(app_main, "TitleScreen", TransitioningTitleScreen)

        # AND an OptionsScreen spy so the dispatch target is observable:
        created_screens: list[str] = []
        real_options_screen = app_main.OptionsScreen

        class RecordingOptionsScreen(real_options_screen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_screens.append("options")

        monkeypatch.setattr(app_main, "OptionsScreen", RecordingOptionsScreen)

        # AND a QUIT event posted on the SECOND pump, so the loop exits
        # after the transition has completed:
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 2:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the loop dispatched SHOW_OPTIONS_SCREEN to a brand-new
        # OptionsScreen instance, and every screen - the startup Title
        # screen AND the transitioned-to Options screen - got its Theme
        # built from a config load immediately before construction:
        assert exit_code == 0
        assert created_screens == ["options"]
        assert order == ["config", "config", "theme", "config", "theme"]

    def test_should_transitionBackToFreshTitleScreen_onOptionsBackAction_andStopMusicOnBothTransitions(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN spies on the AudioManager methods the screens and the
        # loop call (spec 13: Testing - screen transitions in both
        # directions stop any music that was playing):
        calls: list[str] = []
        real_play = audio.AudioManager.play_music_first_match
        real_stop = audio.AudioManager.stop_music

        def spy_play(self, ids):
            calls.append(f"play:{tuple(ids)}")
            return real_play(self, ids)

        def spy_stop(self):
            calls.append("stop")
            return real_stop(self)

        monkeypatch.setattr(audio.AudioManager, "play_music_first_match", spy_play)
        monkeypatch.setattr(audio.AudioManager, "stop_music", spy_stop)

        # AND screen subclasses that record every instantiation and drive
        # the round trip: the first Title screen requests Options on its
        # first handle() call, and the Options screen requests Title on
        # its first handle() call - standing in for button clicks whose
        # own wiring is pinned in test_title_screen.py and
        # test_options_screen.py:
        created_screens: list[str] = []
        real_title_screen = app_main.TitleScreen
        real_options_screen = app_main.OptionsScreen
        title_handle_calls = 0

        class TransitioningTitleScreen(real_title_screen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_screens.append("title")

            def handle(self, events):
                nonlocal title_handle_calls
                title_handle_calls += 1
                if title_handle_calls == 1:
                    return ScreenAction.SHOW_OPTIONS_SCREEN
                return super().handle(events)

        options_handle_calls = 0

        class TransitioningOptionsScreen(real_options_screen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_screens.append("options")

            def handle(self, events):
                nonlocal options_handle_calls
                options_handle_calls += 1
                if options_handle_calls == 1:
                    return ScreenAction.SHOW_TITLE_SCREEN
                return super().handle(events)

        monkeypatch.setattr(app_main, "TitleScreen", TransitioningTitleScreen)
        monkeypatch.setattr(app_main, "OptionsScreen", TransitioningOptionsScreen)

        # AND a QUIT event posted on the third pump, after the round
        # trip has completed:
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 3:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the loop dispatched the round trip through the factory
        # table - startup Title screen, a brand-new OptionsScreen, and a
        # brand-new second TitleScreen (spec 08: Integration, as amended
        # by spec 13),
        assert exit_code == 0
        assert created_screens == ["title", "options", "title"]
        # ...every screen started its own music in its constructor
        # (spec 08 as amended by spec 13; spec 13: Audio handling), the
        # loop stopped the music on BOTH transitions (title->options and
        # options->title), and the finally-block stop covers the loop
        # exit:
        title_play = f"play:{tuple(game_constants.TITLE_SCREEN_MUSIC_IDS)}"
        options_play = f"play:{tuple(game_constants.OPTIONS_SCREEN_MUSIC_IDS)}"
        assert calls == [title_play, "stop", options_play, "stop", title_play, "stop"]

    def test_when_optionsScreenChangesTheme_shouldBuildNextTitleScreenWithThatTheme(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN spies that capture every TitleScreen instance the loop
        # builds, and screen subclasses driving one round trip,
        created_titles: list[app_main.TitleScreen] = []
        created_screens: list[str] = []
        real_title_screen = app_main.TitleScreen
        real_options_screen = app_main.OptionsScreen
        title_handle_calls = 0
        options_handle_calls = 0

        class TransitioningTitleScreen(real_title_screen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_titles.append(self)
                created_screens.append("title")

            def handle(self, events):
                nonlocal title_handle_calls
                title_handle_calls += 1
                if title_handle_calls == 1:
                    return ScreenAction.SHOW_OPTIONS_SCREEN
                return super().handle(events)

        class TransitioningOptionsScreen(real_options_screen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_screens.append("options")

            def handle(self, events):
                nonlocal options_handle_calls
                options_handle_calls += 1
                if options_handle_calls == 1:
                    # Stand in for a theme ChoiceList selection: the
                    # real callback persists through this very call
                    # (spec 13: Interactions and persistence).
                    game_config.set_theme("themes/blue.json")
                    return ScreenAction.SHOW_TITLE_SCREEN
                return super().handle(events)

        monkeypatch.setattr(app_main, "TitleScreen", TransitioningTitleScreen)
        monkeypatch.setattr(app_main, "OptionsScreen", TransitioningOptionsScreen)

        # AND a QUIT event posted on the third pump, after the round
        # trip has completed:
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 3:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the round trip happened,
        assert exit_code == 0
        assert created_screens == ["title", "options", "title"]
        # ...the startup Title screen used the built-in default theme,
        assert (
            created_titles[0]._theme.get_theme_resource_id()
            == game_constants.DEFAULT_THEME_VALUE
        )
        # ...and the second Title screen was built from the freshly
        # persisted config, resolving the theme chosen on the Options
        # screen through the real loader (spec 13: Testing - "the Title
        # screen should use the new values when transitioning back"):
        assert (
            created_titles[1]._theme.get_theme_resource_id()
            == "themes/blue.json"
        )

    def test_when_optionsScreenChangesLanguage_shouldBuildNextTitleScreenInThatLanguageAndPersistIt(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN language resources in the synthesized project: de-at
        # translates the title and the caption but NOTHING else, so the
        # per-key en-us fallback gets exercised end to end (spec 16:
        # partial language fallback):
        languages_dir = synthesized_project / "resources/languages"
        languages_dir.mkdir(parents=True, exist_ok=True)
        (languages_dir / "en-us.json").write_text(
            json.dumps(
                {
                    "main_window": {"caption": "Dust to Dominion"},
                    "title_screen": {
                        "title": "Dust to Dominion",
                        "options": "Options",
                        "exit": "Exit Game",
                        "tactical_mode_b": "Tactical Mode B",
                    },
                }
            ),
            encoding="utf-8",
        )
        (languages_dir / "de-at.json").write_text(
            json.dumps(
                {
                    "main_window": {"caption": "Staub zu Herrschaft"},
                    "title_screen": {"title": "Staub zu Herrschaft"},
                }
            ),
            encoding="utf-8",
        )

        # GIVEN spies that capture every TitleScreen instance the loop
        # builds, and screen subclasses driving one round trip,
        created_titles: list[app_main.TitleScreen] = []
        created_screens: list[str] = []
        real_title_screen = app_main.TitleScreen
        real_options_screen = app_main.OptionsScreen
        title_handle_calls = 0
        options_handle_calls = 0

        class TransitioningTitleScreen(real_title_screen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_titles.append(self)
                created_screens.append("title")

            def handle(self, events):
                nonlocal title_handle_calls
                title_handle_calls += 1
                if title_handle_calls == 1:
                    return ScreenAction.SHOW_OPTIONS_SCREEN
                return super().handle(events)

        class TransitioningOptionsScreen(real_options_screen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_screens.append("options")

            def handle(self, events):
                nonlocal options_handle_calls
                options_handle_calls += 1
                if options_handle_calls == 1:
                    # Stand in for a language ChoiceList selection: the
                    # real callback goes through the singleton run()
                    # initialized, which validates and persists through
                    # this very call (spec 13, as amended by spec 16).
                    language.get_language_manager().set_current_language("de-at")
                    return ScreenAction.SHOW_TITLE_SCREEN
                return super().handle(events)

        monkeypatch.setattr(app_main, "TitleScreen", TransitioningTitleScreen)
        monkeypatch.setattr(app_main, "OptionsScreen", TransitioningOptionsScreen)

        # AND a QUIT event posted on the third pump, after the round
        # trip has completed; the window caption is observed there - the
        # language change happened on the second pump, and the caption
        # refresh is immediate, unlike the widget text (spec 02, as
        # amended by spec 16):
        observed_caption: dict[str, str] = {}
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 3:
                observed_caption["value"] = pygame.display.get_caption()[0]
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the round trip happened,
        assert exit_code == 0
        assert created_screens == ["title", "options", "title"]
        # ...the startup Title screen shows the default language's
        # RESOLVED text - no raw key names on screen (spec 16 stage 4),
        # including the spec 18 Tactical Mode B button:
        assert created_titles[0]._title.text == "Dust to Dominion"
        assert created_titles[0]._ui.widgets[0].text == "Tactical Mode B"
        assert created_titles[0]._ui.widgets[1].text == "Options"
        assert created_titles[0]._ui.widgets[2].text == "Exit Game"
        # ...the Title screen built AFTER the change shows the de-at
        # title, while keys de-at never translated fall back to their
        # en-us text (spec 16: Testing - the change takes effect on the
        # next screen transition),
        assert created_titles[1]._title.text == "Staub zu Herrschaft"
        # de-at translates ONLY the title, so all three menu buttons
        # fall back to their en-us text, per key:
        assert created_titles[1]._ui.widgets[0].text == "Tactical Mode B"
        assert created_titles[1]._ui.widgets[1].text == "Options"
        assert created_titles[1]._ui.widgets[2].text == "Exit Game"
        # ...the window caption already carries the de-at text (the
        # best-effort refresh rode the language change itself),
        assert observed_caption["value"] == "Staub zu Herrschaft"
        # ...and the choice is on disk for the next game start (spec 16:
        # Testing - persists across game restarts):
        payload = json.loads(
            (bootstrapped_persistence / "game.json").read_text(encoding="utf-8")
        )
        assert payload["language"] == "de-at"

    def test_should_transitionToFreshTacticalScreen_andBack_toTitle_onTacticalModeBAction_andStopMusicOnBothTransitions(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN spies on the AudioManager methods the screens and the
        # loop call (spec 18: Amendments and integration - the Title-
        # to-tactical pair honors the same music precedent as every
        # other transition):
        calls: list[str] = []
        real_play = audio.AudioManager.play_music_first_match
        real_stop = audio.AudioManager.stop_music

        def spy_play(self, ids):
            calls.append(f"play:{tuple(ids)}")
            return real_play(self, ids)

        def spy_stop(self):
            calls.append("stop")
            return real_stop(self)

        monkeypatch.setattr(audio.AudioManager, "play_music_first_match", spy_play)
        monkeypatch.setattr(audio.AudioManager, "stop_music", spy_stop)

        # AND screen classes that record every instantiation and drive
        # the round trip: the first Title screen requests Mode B on its
        # first handle() call - standing in for the temporary button
        # click whose own wiring is pinned in test_title_screen.py -
        # and a FAKE screen class stands in for TacticalScreen on the
        # far side (spec 18: Amendments and integration): this test's
        # job is dispatch wiring and the music precedent, not the
        # screen's own behavior (pinned in test_tactical_screen.py):
        created_screens: list[str] = []
        real_title_screen = app_main.TitleScreen
        title_handle_calls = 0
        tactical_handle_calls = 0

        class TransitioningTitleScreen(real_title_screen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_screens.append("title")

            def handle(self, events):
                nonlocal title_handle_calls
                title_handle_calls += 1
                if title_handle_calls == 1:
                    return ScreenAction.SHOW_TACTICAL_MODE_B_SCREEN
                return super().handle(events)

        class StubTacticalScreen(app_main.Screen):
            def __init__(self, *args, **kwargs):
                super().__init__()
                created_screens.append("tactical")

            def handle(self, events):
                nonlocal tactical_handle_calls
                tactical_handle_calls += 1
                if tactical_handle_calls == 1:
                    return ScreenAction.SHOW_TITLE_SCREEN
                return None

        monkeypatch.setattr(app_main, "TitleScreen", TransitioningTitleScreen)
        monkeypatch.setattr(app_main, "TacticalScreen", StubTacticalScreen)

        # AND a QUIT event posted on the third pump, after the round
        # trip has completed:
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 3:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the loop dispatched the round trip through the dispatch
        # table (spec 08: Integration, as amended by spec 18): startup
        # Title screen, a brand-new tactical screen instance, and a
        # brand-new second TitleScreen,
        assert exit_code == 0
        assert created_screens == ["title", "tactical", "title"]
        # ...every screen started its own music in its constructor -
        # the stub requests none (spec 18: Audio) - the loop stopped
        # the music on BOTH transitions (title->tactical and
        # tactical->title; the second stop is a no-op on a silent
        # screen, but the precedent is the loop's, not the screen's),
        # and the finally-block stop covers the loop exit:
        title_play = f"play:{tuple(game_constants.TITLE_SCREEN_MUSIC_IDS)}"
        assert calls == [title_play, "stop", "stop", title_play, "stop"]

    def test_when_screenRequestsTacticalModeB_shouldBuildTheScreenWithAFreshThemeFromLatestConfig(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN spies recording every config load and Theme build, in
        # order (spec 08: Integration, as amended by spec 18 - the same
        # fresh-Theme-before-every-screen contract the Options
        # transition pinned):
        order: list[str] = []
        real_load = app_main.game_config.load_game_config

        def spy_load():
            order.append("config")
            return real_load()

        monkeypatch.setattr(app_main.game_config, "load_game_config", spy_load)

        real_theme = app_main.Theme

        def spy_theme(theme_value: str, font_value: str, loader) -> app_main.Theme:
            order.append("theme")
            return real_theme(theme_value, font_value, loader)

        monkeypatch.setattr(app_main, "Theme", spy_theme)

        # AND a TitleScreen that requests Mode B on its first
        # handle() call, and a fake screen class standing in for
        # TacticalScreen that records the Theme it was constructed
        # with (spec 18: Amendments and integration - fake screen
        # classes, not the real one):
        handle_calls = 0
        real_title_screen = app_main.TitleScreen
        received_themes: list = []

        class TransitioningTitleScreen(real_title_screen):
            def handle(self, events):
                nonlocal handle_calls
                handle_calls += 1
                if handle_calls == 1:
                    return ScreenAction.SHOW_TACTICAL_MODE_B_SCREEN
                return super().handle(events)

        class RecordingTacticalStub(app_main.Screen):
            def __init__(self, theme, loader, *args, **kwargs):
                super().__init__()
                received_themes.append(theme)

            def handle(self, events):
                return None

        monkeypatch.setattr(app_main, "TitleScreen", TransitioningTitleScreen)
        monkeypatch.setattr(app_main, "TacticalScreen", RecordingTacticalStub)

        # AND a QUIT event posted on the SECOND pump, so the loop exits
        # after the transition has completed:
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 2:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() executes,
        exit_code = app_main.run()

        # THEN the transition's screen got its Theme built from a
        # config load immediately before construction - the startup
        # Title (config, config, theme: run()'s own load plus the
        # screen creation) and the tactical transition (config, theme)
        # in order (spec 08: Integration, as amended by spec 18):
        assert exit_code == 0
        assert order == ["config", "config", "theme", "config", "theme"]
        # ...and the constructed screen received a real Theme object:
        assert len(received_themes) == 1
        assert isinstance(received_themes[0], real_theme)

    def test_createScreen_withTacticalModeBAction_shouldBuildAFreshRealTacticalScreen(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
    ) -> None:
        # GIVEN the dispatch table as wired (spec 18: Amendment 1 -
        # the entry stage 1 deliberately deferred until the screen
        # existed),
        assert (
            ScreenAction.SHOW_TACTICAL_MODE_B_SCREEN
            in app_main._SCREEN_FACTORIES
        )

        # WHEN _create_screen builds the screen the action maps to -
        # twice, with the same shared loader,
        loader = resource_loader.ResourceLoader()
        first = app_main._create_screen(
            ScreenAction.SHOW_TACTICAL_MODE_B_SCREEN, loader
        )
        second = app_main._create_screen(
            ScreenAction.SHOW_TACTICAL_MODE_B_SCREEN, loader
        )

        # THEN it is a REAL TacticalScreen - the class the factory
        # constructs (the loop tests above stub it precisely so they
        # can observe construction; this test pins the real wiring),
        assert isinstance(first, app_main.TacticalScreen)
        # ...a brand-new instance on every transition (spec 08:
        # Integration),
        assert first is not second
        # ...carrying a Theme built from the latest config and the
        # shared loader (spec 13 pattern):
        assert isinstance(first._theme, app_main.Theme)
        assert first._resource_loader is loader

    def test_when_screenRequestsUndispatchedAction_shouldLogErrorAndKeepRenderingFrames(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN a wiring bug: SHOW_OPTIONS_SCREEN is removed from the
        # dispatch table (monkeypatch restores it after the test) while
        # a TitleScreen subclass keeps requesting it for three frames -
        # the exact "screen asks for a screen this build cannot provide"
        # scenario the loop must survive. The regression this pins: the
        # old code ``continue``d past rendering AND the frame limiter,
        # so a screen stuck on an undispatched action spun the CPU on an
        # invisible loop instead of keeping a frame-limited one:
        monkeypatch.delitem(
            app_main._SCREEN_FACTORIES, ScreenAction.SHOW_OPTIONS_SCREEN
        )
        handle_calls = 0
        real_title_screen = app_main.TitleScreen

        class StuckTitleScreen(real_title_screen):
            def handle(self, events):
                nonlocal handle_calls
                handle_calls += 1
                if handle_calls <= 3:
                    return ScreenAction.SHOW_OPTIONS_SCREEN
                return super().handle(events)

        monkeypatch.setattr(app_main, "TitleScreen", StuckTitleScreen)

        # AND counters on the two steps only a COMPLETE frame reaches:
        # the present and the frame limiter.
        frame_steps: list[str] = []
        real_flip = pygame.display.flip

        def flip_spy(*args, **kwargs):
            frame_steps.append("flip")
            return real_flip(*args, **kwargs)

        monkeypatch.setattr(pygame.display, "flip", flip_spy)
        # ``pygame.time.Clock`` is a C type that refuses both method
        # patching and subclassing, so swap the module attribute for a
        # pure-Python counting wrapper (the loop looks the class up at
        # call time and only ever constructs it and calls ``tick``):
        real_clock = pygame.time.Clock

        class CountingClock:
            def __init__(self, *args, **kwargs):
                self._real = real_clock(*args, **kwargs)

            def tick(self, *args, **kwargs):
                frame_steps.append("tick")
                return self._real.tick(*args, **kwargs)

        monkeypatch.setattr(pygame.time, "Clock", CountingClock)

        # AND a QUIT event posted on the fourth pump, after the three
        # stuck frames have run:
        pump_count = 0
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal pump_count
            pump_count += 1
            if pump_count == 4:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        error_records: list[str] = []
        sink_id = logger.add(
            lambda message: error_records.append(str(message)), level="ERROR"
        )
        try:
            # WHEN run() executes,
            exit_code = app_main.run()
        finally:
            logger.remove(sink_id)

        # THEN the wiring bug was logged once per stuck frame...
        assert exit_code == 0
        assert len(error_records) == 3
        assert all("unhandled" in record for record in error_records)
        # ...every stuck frame still presented and frame-limited (the
        # fourth pump's QUIT exits before rendering):
        assert frame_steps == ["flip", "tick"] * 3
        # ...the loop survived all four pumps, and the game kept
        # running on the original screen the whole time:
        assert handle_calls == 4

    def test_when_unrelated_pygame_modules_fail_should_open_window_and_exit_cleanly(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # GIVEN a machine whose unrelated pygame modules fail (e.g. a
        # headless server without MIDI or joystick drivers) - simulated by
        # inflating the failure count pygame.init reports - while display,
        # mixer, and font come up fine (spec 03: only those three are
        # required):
        pygame.init()
        real_init = pygame.init

        def init_with_unrelated_failures():
            successes, failures = real_init()
            return successes, failures + 3

        monkeypatch.setattr(pygame, "init", init_with_unrelated_failures)

        # Post a QUIT event on the first event pump so the (otherwise
        # infinite) skeletal loop terminates hermetically:
        first_pump = True
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            nonlocal first_pump
            if first_pump:
                first_pump = False
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        # WHEN run() is invoked:
        exit_code = app_main.run()

        # THEN startup proceeds normally - unrelated module failures are
        # not fatal:
        assert exit_code == 0

    def test_should_return_nonzero_when_persistence_dir_cannot_be_created(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A regular file in the path guarantees mkdir -p fails (spec 00).
        blocker_file = tmp_path / "blocker"
        blocker_file.write_text("i am a file", encoding="utf-8")
        monkeypatch.setenv("DUST_TO_DOMINION_HOME", str(blocker_file / "impossible"))

        error_records: list[str] = []
        sink_id = logger.add(
            lambda message: error_records.append(str(message)), level="ERROR"
        )
        try:
            exit_code = app_main.run()
        finally:
            logger.remove(sink_id)

        # The failure is logged before the process aborts...
        assert exit_code == 1
        assert any("persistence" in record.lower() for record in error_records)
        # ...and the window must never have been created in that case:
        assert not pygame.display.get_init()


class TestStartupOrder:
    def test_should_run_config_then_pygame_then_resources_then_audio_then_window_then_screenWithTheme(
        self, bootstrapped_persistence: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Spec 03 startup order as amended by specs 04, 05, and 13:
        # (1) config, (2) pygame init, (3) resource loading,
        # (4) AudioManager initialization, (5) main window, (6) the
        # startup screen - and the Theme is no longer built once before
        # the window: the screen factory builds it from a fresh config
        # load right before each screen is instantiated (spec 04, as
        # amended by spec 13). Record the call order without replacing
        # the real work (pygame must really init for the event loop to
        # run under the dummy driver).
        order: list[str] = []

        def spy_load_config():
            order.append("config")
            return GameConfig()

        monkeypatch.setattr(app_main.game_config, "load_game_config", spy_load_config)

        real_init_pygame = app_main._init_pygame

        def spy_init_pygame():
            real_init_pygame()
            order.append("pygame")

        monkeypatch.setattr(app_main, "_init_pygame", spy_init_pygame)

        def spy_load_resources(self, config):
            order.append("resources")

        monkeypatch.setattr(app_main.ResourceLoader, "load", spy_load_resources)

        real_theme = app_main.Theme

        def spy_theme(theme_value: str, font_value: str, loader) -> app_main.Theme:
            order.append("ui")
            return real_theme(theme_value, font_value, loader)

        monkeypatch.setattr(app_main, "Theme", spy_theme)

        real_init_audio = app_main.audio.init_audio_manager

        def spy_init_audio(loader, config):
            order.append("audio")
            # Really initialize: the loop's music stop (spec 08) needs
            # the singleton, and this test records order without
            # replacing the real work.
            return real_init_audio(loader, config)

        monkeypatch.setattr(app_main.audio, "init_audio_manager", spy_init_audio)

        def spy_open_window(self, config=None):
            order.append("window")

        monkeypatch.setattr(app_main.MainWindow, "open", spy_open_window)

        # Terminate the (otherwise infinite) loop hermetically.
        real_event_get = pygame.event.get

        def event_get(*args, **kwargs):
            pygame.event.post(pygame.event.Event(pygame.QUIT))
            return real_event_get(*args, **kwargs)

        monkeypatch.setattr(pygame.event, "get", event_get)

        assert app_main.run() == 0
        # The trailing "config", "ui" pair is the startup screen's
        # factory: a fresh config load, then the Theme it feeds.
        assert order == [
            "config",
            "pygame",
            "resources",
            "audio",
            "window",
            "config",
            "ui",
        ]


class TestInitPygame:
    """The required-modules rule for pygame initialization (spec 03 step 2)."""

    def test_when_unrelated_pygame_modules_fail_should_not_raise(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # GIVEN a machine where unrelated pygame modules (midi, joystick,
        # ...) fail but display and mixer initialize fine. Simulated by
        # inflating the failure count pygame.init reports:
        pygame.init()
        real_init = pygame.init

        def init_with_unrelated_failures():
            successes, failures = real_init()
            return successes, failures + 2

        monkeypatch.setattr(pygame, "init", init_with_unrelated_failures)

        # WHEN _init_pygame is invoked:
        # THEN no error is raised (spec 03: only display, mixer, and font
        # must succeed):
        app_main._init_pygame()

    def test_when_display_fails_to_initialize_should_raise_pygame_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # GIVEN pygame whose display module fails to initialize (spec 03:
        # display is a required module, so this is fatal):
        pygame.init()
        monkeypatch.setattr(pygame.display, "get_init", lambda: False)

        # WHEN _init_pygame is invoked:
        # THEN a pygame.error naming the display is raised:
        with pytest.raises(pygame.error, match="display"):
            app_main._init_pygame()

    def test_when_mixer_fails_to_initialize_should_raise_pygame_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # GIVEN pygame whose mixer module fails to initialize (spec 03: the
        # mixer is a required module - audio resources - so this is fatal):
        pygame.init()
        monkeypatch.setattr(pygame.mixer, "get_init", lambda: False)

        # WHEN _init_pygame is invoked:
        # THEN a pygame.error naming the mixer is raised:
        with pytest.raises(pygame.error, match="mixer"):
            app_main._init_pygame()

    def test_when_font_fails_to_initialize_should_raise_pygame_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # GIVEN pygame whose font module fails to initialize (spec 03: the
        # font module is a required module - font resources - so this is
        # fatal):
        pygame.init()
        monkeypatch.setattr(pygame.font, "get_init", lambda: False)

        # WHEN _init_pygame is invoked:
        # THEN a pygame.error naming the font module is raised:
        with pytest.raises(pygame.error, match="font"):
            app_main._init_pygame()


class TestStartupFailures:
    def test_when_pygame_init_fails_should_exit_1_without_opening_window(
        self, bootstrapped_persistence: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # GIVEN a persistence dir and a failing pygame initialization (spec
        # 03: a failing required module - display, mixer, or font - is
        # fatal):
        def failing_init_pygame():
            raise pygame.error("no video device available")

        monkeypatch.setattr(app_main, "_init_pygame", failing_init_pygame)
        window_opened: list[object] = []
        monkeypatch.setattr(
            app_main.MainWindow,
            "open",
            lambda self, config=None: window_opened.append(config),
        )

        # WHEN run() is invoked:
        exit_code = app_main.run()

        # THEN startup aborts with exit code 1 and the window never opens:
        assert exit_code == 1
        assert not window_opened

    def test_when_no_resources_found_should_exit_1_without_opening_window(
        self, bootstrapped_persistence: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Spec 03: no resources anywhere -> NoResourcesFoundError and exit
        # code 1. (The empty resources/ dir is not an error by itself; the
        # scan simply completes with zero resources found.)
        (tmp_path / "resources").mkdir()  # exists, but holds nothing
        monkeypatch.setattr(resource_loader, "game_directory", lambda: tmp_path)
        window_opened: list[object] = []
        monkeypatch.setattr(
            app_main.MainWindow,
            "open",
            lambda self, config=None: window_opened.append(config),
        )

        # WHEN run() is invoked with the REAL resource loader:
        exit_code = app_main.run()

        # THEN startup aborts with exit code 1 and the window never opens:
        assert exit_code == 1
        assert not window_opened

    def test_when_required_resource_missing_should_exit_1_without_opening_window(
        self,
        bootstrapped_persistence: Path,
        synthesized_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Spec 03 (stage 8): a required resource id that does not resolve
        # aborts startup with MissingRequiredResourceError (exit code 1).
        # The synthesized tree carries a text file and a theme but no
        # font, so the master list pinned here (the UI default font)
        # cannot resolve - with the REAL loader, no load() stubbing.
        game_constants.REQUIRED_RESOURCE_IDS = frozenset(
            {game_constants.UI_DEFAULT_FONT}
        )
        window_opened: list[object] = []
        monkeypatch.setattr(
            app_main.MainWindow,
            "open",
            lambda self, config=None: window_opened.append(config),
        )

        # WHEN run() is invoked:
        exit_code = app_main.run()

        # THEN startup aborts with exit code 1 and the window never opens:
        assert exit_code == 1
        assert not window_opened

    @pytest.mark.parametrize(
        "resource_error",
        [
            NoResourcesFoundError,
            ResourceLoadError,
            UnsupportedResourceVersionError,
            MissingRequiredResourceError,
        ],
    )
    def test_when_resource_loader_raises_resource_error_should_exit_1_without_opening_window(
        self,
        bootstrapped_persistence: Path,
        monkeypatch: pytest.MonkeyPatch,
        resource_error: type[ResourceError],
    ) -> None:
        # GIVEN a resource loader whose load() fails with a ResourceError
        # subtype (spec 03: such failures are fatal, exit code 1):
        def failing_load(self, config):
            raise resource_error("deliberate failure for this test")

        monkeypatch.setattr(app_main.ResourceLoader, "load", failing_load)
        window_opened: list[object] = []
        monkeypatch.setattr(
            app_main.MainWindow,
            "open",
            lambda self, config=None: window_opened.append(config),
        )

        # WHEN run() is invoked:
        exit_code = app_main.run()

        # THEN startup aborts with exit code 1 and the window never opens:
        assert exit_code == 1
        assert not window_opened
