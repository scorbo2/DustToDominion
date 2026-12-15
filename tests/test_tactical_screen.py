"""Unit tests for the Mode B tactical screen (spec 18: TacticalScreen).

Screen-level tests run on the dummy SDL driver like every pygame test;
the pure flight model itself is covered pygame-free in
``tests/test_tactical_world.py``, and the dispatch wiring plus the
music precedent for the new screen pair live in ``tests/test_main.py``.

The screen's tests assert against the SHARED placeholder profile
(``PLAYER_SHIP_PROFILE`` from ``dtd.tactical.screen``) rather than
rebuilding one from the same constants - screen and tests cannot drift
into two different placeholder ships (spec 18: The placeholder profile).
"""
from __future__ import annotations

import random

import pygame
import pytest
from loguru import logger

from dtd import audio, game_constants
from dtd.resource_loader import ResourceLoader
from dtd.screens.base import ScreenAction
from dtd.screens.starfield import Star
from dtd.tactical.screen import PLAYER_SHIP_PROFILE, TacticalScreen
from dtd.tactical.world import initial_ship_state
from dtd.ui import Theme
from helpers_pixels import BLACK

WORLD_W = game_constants.TACTICAL_MODE_B_WORLD_W
WORLD_H = game_constants.TACTICAL_MODE_B_WORLD_H

FILL = game_constants.TACTICAL_FALLBACK_SHIP_FILL_COLOR
OUTLINE = game_constants.TACTICAL_FALLBACK_SHIP_OUTLINE_COLOR


@pytest.fixture(autouse=True)
def _audio_singleton(silent_audio_manager: audio.AudioManager) -> None:
    """Mirror the startup precondition: the real game initializes the
    AudioManager before any screen exists (spec 05), so a constructor
    that touches audio finds the singleton - and the music-spy test
    below can prove this screen requests nothing (spec 18: Audio)."""


class _StubResourceLoader(ResourceLoader):
    """A loader whose image lookups come from a fixed dict (the title-
    screen stub pattern). ``get_converted_image`` delegates to
    ``get_image_resource`` internally, so overriding the latter feeds
    sprite resolution - headless, it hands back the raw surface
    (spec 03: no video mode)."""

    def __init__(self, images: dict[str, pygame.Surface]) -> None:
        super().__init__()
        self._images = images
        self.requested_ids: list[str] = []

    def get_image_resource(self, resource_id: str) -> pygame.Surface | None:
        self.requested_ids.append(resource_id)
        return self._images.get(resource_id)


def _screen(
    loader: ResourceLoader | None = None, seed: int = 1
) -> TacticalScreen:
    """A screen over a stub loader (nothing resolves unless the test
    supplies images), with a seeded starfield for determinism."""
    return TacticalScreen(
        Theme("", "", ResourceLoader()),
        loader if loader is not None else _StubResourceLoader({}),
        rng=random.Random(seed),
    )


def _ship_snapshot(ship) -> tuple:
    return (ship.x, ship.y, ship.vx, ship.vy, ship.angle)


class TestTacticalScreenConstruction:
    def test_constructor_shouldBuildAFreshInitialShipState(self) -> None:
        # GIVEN the world dimensions,
        # WHEN the screen is constructed,
        screen = _screen()
        # THEN the ship starts exactly where the factory says - world
        # center, heading 270 (up), at rest (spec 18: Lifecycle: every
        # entry spawns a fresh ship):
        expected = initial_ship_state(WORLD_W, WORLD_H)
        assert _ship_snapshot(screen._ship) == _ship_snapshot(expected)

    def test_twoScreens_withTheSameSeed_shouldHaveIdenticalStarfields(self) -> None:
        # GIVEN two screens built with the same rng seed,
        first = _screen(seed=7)
        second = _screen(seed=7)

        # THEN their starfields are identical (the seeded_rng pattern,
        # spec 18: Testing):
        assert [(s.x, s.y, s.brightness, s.direction) for s in first._stars] == [
            (s.x, s.y, s.brightness, s.direction) for s in second._stars
        ]

    def test_constructor_shouldRequestNoMusicPlayback(
        self, silent_audio_manager: audio.AudioManager
    ) -> None:
        # GIVEN a recorder on the singleton's music entry point,
        requested: list[tuple[str, ...]] = []
        silent_audio_manager.play_music_first_match = (
            lambda ids: requested.append(tuple(ids))
        )

        # WHEN the screen is constructed,
        _screen()

        # THEN it requests no music at all: the deferral is real, not
        # accidental silence (spec 18: Audio - tactical music/SFX ids
        # are not designed yet).
        assert requested == []


class TestTacticalScreenInput:
    def test_handle_withEscapeKeydown_shouldReturnShowTitleScreen(self) -> None:
        # GIVEN the screen,
        screen = _screen()

        # WHEN ESC arrives,
        events = [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)]

        # THEN the screen reports the Title Screen transition via the
        # base-class _esc_action plumbing (spec 08: Code layout):
        assert screen.handle(events) is ScreenAction.SHOW_TITLE_SCREEN

    def test_handle_withUnrelatedKeydown_shouldReturnNone(self) -> None:
        # GIVEN the screen with no pending intent,
        screen = _screen()

        # WHEN an unrelated key arrives,
        events = [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_a)]

        # THEN no action is requested:
        assert screen.handle(events) is None

    def test_update_withKeyUpHeld_shouldThrust_thenReleaseShouldCoast(self) -> None:
        # GIVEN the screen (the ship spawns facing up, at rest),
        screen = _screen()

        # WHEN the Up arrow is held for a frame,
        screen.update([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_UP)])

        # THEN the held key decoded into a thrusting intent: facing up
        # (270°), thrust drives vy negative - and sin(270°) is exactly
        # -1.0, so the delta is exactly accel (spec 18: Controls and
        # input, probed through the ship state per spec 18: Testing):
        assert screen._ship.vy == -(PLAYER_SHIP_PROFILE.max_thrust / PLAYER_SHIP_PROFILE.mass)
        assert abs(screen._ship.vx) < 1e-12

        # WHEN the Up arrow is released,
        screen.update([pygame.event.Event(pygame.KEYUP, key=pygame.K_UP)])

        # THEN coasting resumes on that very step: the velocity is
        # preserved and friction-scaled, not reset (the coast factor at
        # the reference mass is exactly the profile's friction):
        released_vy = screen._ship.vy
        assert released_vy == pytest.approx(
            -(PLAYER_SHIP_PROFILE.max_thrust / PLAYER_SHIP_PROFILE.mass)
            * PLAYER_SHIP_PROFILE.friction
        )
        assert abs(released_vy) < PLAYER_SHIP_PROFILE.max_thrust

        # AND every frame after, coasting keeps decaying by exactly the
        # friction factor:
        screen.update([])
        assert screen._ship.vy == pytest.approx(
            released_vy * PLAYER_SHIP_PROFILE.friction
        )

    def test_update_withTurnKeysHeld_shouldProduceTheSpecIntents(self) -> None:
        # GIVEN the screen (spawn heading 270°),
        screen = _screen()

        # WHEN Left is held,
        screen.update([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_LEFT)])

        # THEN the turning intent is -1 (counter-clockwise: the angle
        # retreats by exactly turn_rate):
        assert screen._ship.angle == 270.0 - PLAYER_SHIP_PROFILE.turn_rate

        # WHEN Right joins (both turn keys held),
        screen.update([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT)])

        # THEN the intents cancel to 0 - the screen arbitrates, the
        # simulation never has to:
        assert screen._ship.angle == 270.0 - PLAYER_SHIP_PROFILE.turn_rate

        # WHEN Left is released (Right alone remains),
        screen.update([pygame.event.Event(pygame.KEYUP, key=pygame.K_LEFT)])

        # THEN the intent is +1 again (clockwise: the angle advances):
        assert screen._ship.angle == 270.0

    def test_update_withRightKeyAlone_shouldAdvanceTheAngle(self) -> None:
        # GIVEN a fresh screen,
        screen = _screen()

        # WHEN only Right is held,
        screen.update([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT)])

        # THEN the turning intent is +1 (clockwise on a +Y-down
        # screen):
        assert screen._ship.angle == 270.0 + PLAYER_SHIP_PROFILE.turn_rate


class TestTacticalScreenUpdate:
    def test_update_shouldPerformExactlyOneFlightStepPerCall(self) -> None:
        # GIVEN the screen just after a thrust frame with the key now
        # released (the steps to measure are coasting, so the expected
        # delta is exactly one friction multiplication),
        screen = _screen()
        screen.update([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_UP)])
        screen.update([pygame.event.Event(pygame.KEYUP, key=pygame.K_UP)])
        before = _ship_snapshot(screen._ship)

        # WHEN one empty-events frame updates,
        screen.update([])

        # THEN the state advanced by exactly one step's worth - one
        # friction multiplication and one integration, no more (a
        # second step would decay the velocity twice):
        after = _ship_snapshot(screen._ship)
        assert after[4] == before[4]  # angle: no turn held
        assert after[2] == pytest.approx(before[2] * PLAYER_SHIP_PROFILE.friction, abs=1e-15)
        assert after[3] == pytest.approx(before[3] * PLAYER_SHIP_PROFILE.friction)
        assert after[0] == pytest.approx(before[0] + after[2])
        assert after[1] == pytest.approx(before[1] + after[3])

    def test_update_shouldAdvanceTheStarfieldTwinkle(self) -> None:
        # GIVEN the screen with its generated starfield,
        screen = _screen()
        before = [star.brightness for star in screen._stars]

        # WHEN one frame updates,
        screen.update([])

        # THEN every star moved exactly one brightness step (the
        # starfield.advance pattern - the twinkle is a per-frame duty
        # independent of the flight step):
        for star, previous in zip(screen._stars, before):
            assert abs(star.brightness - previous) == game_constants.STARFIELD_BRIGHTNESS_STEP


class TestTacticalScreenDraw:
    def test_draw_shouldPaintStarsAsSinglePixels_thenTheShipOverThem(self) -> None:
        # GIVEN a screen whose starfield is two known stars - one
        # exactly at the ship's position, one far away,
        screen = _screen()
        screen._stars = [
            Star(x=960, y=540, brightness=100, direction=1),
            Star(x=100, y=200, brightness=77, direction=1),
        ]
        surface = pygame.Surface((WORLD_W, WORLD_H))  # scale 1.0

        # WHEN the screen renders,
        screen.draw(surface)

        # THEN the far star survives as a single physical pixel at its
        # design-space position (spec 08: single pixels, never scaled
        # rects),
        assert surface.get_at((100, 200))[:3] == (77, 77, 77)
        # ...and the ship draws OVER the star at the ship's position:
        # the fallback triangle's centroid is the ship position, so the
        # star's pixel is ship fill, not star gray (draw order:
        # starfield, then ship - spec 18: Rendering):
        assert surface.get_at((960, 540))[:3] == FILL

    def test_draw_shouldRenderTheShipRotatedToItsHeading(self) -> None:
        # GIVEN a screen with no background noise and the fallback
        # shape (deterministic geometry),
        screen = _screen()
        screen._stars = []

        # WHEN it draws at heading 0 (apex along +X),
        screen._ship.angle = 0.0
        surface = pygame.Surface((WORLD_W, WORLD_H))
        screen.draw(surface)

        # THEN the apex-side pixel (10px along the heading, inside the
        # triangle) is ship-colored, and a pixel 17px perpendicular is
        # background (the triangle is only ~6.7px half-wide at the
        # centroid's forward plane):
        assert surface.get_at((970, 540)) != BLACK
        assert surface.get_at((960, 557)) == BLACK

        # WHEN it draws at heading 90 (apex along +Y) - same position,
        screen._ship.angle = 90.0
        surface = pygame.Surface((WORLD_W, WORLD_H))
        screen.draw(surface)

        # THEN the pattern rotated: the probes swap sides (spec 18:
        # Testing - a ship at angle 0 and the same ship at angle 90
        # produce different pixel patterns at the same position):
        assert surface.get_at((960, 550)) != BLACK
        assert surface.get_at((977, 540)) == BLACK

    def test_draw_withResolvingLoader_shouldUseTheSprite_notTheFallback(
        self,
    ) -> None:
        # GIVEN a loader resolving the ship sprite - a 32x32 green
        # surface with a distinctive black 8x8 marker at the top-left,
        # so both the draw and the rotation are observable against the
        # black background and the gray fallback,
        sprite = pygame.Surface((32, 32))
        sprite.fill((0, 255, 0))
        sprite.fill((0, 0, 0), pygame.Rect(0, 0, 8, 8))
        loader = _StubResourceLoader({game_constants.PLAYER_SHIP_IMAGE_ID: sprite})
        screen = _screen(loader)
        screen._stars = []
        warnings: list[str] = []
        sink_id = logger.add(warnings.append, level="WARNING")

        # WHEN the screen draws (spawn heading 270°, so pygame's
        # rotate(-270) maps the marker to the drawn surface's
        # bottom-left),
        try:
            surface = pygame.Surface((WORLD_W, WORLD_H))
            screen.draw(surface)
        finally:
            logger.remove(sink_id)

        # THEN the sprite was requested exactly once, via the
        # display-format policy, by its constant name:
        assert loader.requested_ids == [game_constants.PLAYER_SHIP_IMAGE_ID]
        # ...the resolved surface is drawn centered on the ship's
        # position (32x32 at scale 1: x in [944, 976), y in [524, 556)),
        # body green where the background is black:
        assert surface.get_at((960, 540))[:3] == (0, 255, 0)
        # ...rotated to the heading: the marker sits at the rotated
        # surface's bottom-left, and the top-left corner is clean body
        # (an unrotated or wrongly-rotated draw would flip these):
        assert surface.get_at((946, 552))[:3] == (0, 0, 0)
        assert surface.get_at((946, 526))[:3] == (0, 255, 0)
        # ...in place of the fallback - the fallback apex region (4px
        # above the sprite's top edge at heading 270) stays background,
        # and nothing about the triangle is drawn:
        assert surface.get_at((960, 521)) == BLACK
        # ...and no warning was logged (spec 18: Testing - happy path):
        assert warnings == []

    def test_draw_withNothingResolving_shouldDrawFallback_andLogExactlyOneWarning(
        self,
    ) -> None:
        # GIVEN a loader where nothing resolves,
        loader = _StubResourceLoader({})
        screen = _screen(loader)
        screen._stars = []
        warnings: list[str] = []
        sink_id = logger.add(warnings.append, level="WARNING")

        # WHEN the screen draws two consecutive frames,
        try:
            first = pygame.Surface((WORLD_W, WORLD_H))
            screen.draw(first)
            second = pygame.Surface((WORLD_W, WORLD_H))
            screen.draw(second)
        finally:
            logger.remove(sink_id)

        # THEN the fallback triangle is drawn - the ship is never
        # invisible (centroid pixel is fill):
        assert first.get_at((960, 540))[:3] == FILL
        assert second.get_at((960, 540))[:3] == FILL
        # ...and exactly ONE warning was logged across the two draws -
        # not per-frame spam (spec 18: Player ship):
        assert len(warnings) == 1
        # ...the sprite id was attempted exactly once: the loader's
        # store is fixed for the process lifetime (spec 03), so a later
        # retry cannot find anything new:
        assert loader.requested_ids == [game_constants.PLAYER_SHIP_IMAGE_ID]

    def test_draw_atTwoSurfaceSizes_shouldKeepWorldState_andScaleContent(
        self,
    ) -> None:
        # GIVEN a screen with a generated starfield,
        screen = _screen(seed=3)
        ship_before = _ship_snapshot(screen._ship)
        stars_before = [(s.x, s.y, s.brightness) for s in screen._stars]

        # WHEN it renders at the design resolution and then at half
        # size (a simulated F11 resolution change),
        screen.draw(pygame.Surface((WORLD_W, WORLD_H)))
        small = pygame.Surface((WORLD_W // 2, WORLD_H // 2))
        screen.draw(small)

        # THEN drawing changed no world state and did not regenerate
        # the starfield (the F11 invariant, spec 18: Controls and
        # input):
        assert _ship_snapshot(screen._ship) == ship_before
        assert [(s.x, s.y, s.brightness) for s in screen._stars] == stars_before

        # AND content scales with the surface: a known star paints at
        # the scaled position as a single physical pixel,
        screen._stars = [Star(x=100, y=200, brightness=100, direction=1)]
        small2 = pygame.Surface((WORLD_W // 2, WORLD_H // 2))
        screen.draw(small2)
        assert small2.get_at((50, 100))[:3] == (100, 100, 100)
        # ...and the ship scales too: at 0.5 the centroid lands at
        # pixel (480, 270), still ship fill:
        assert small2.get_at((480, 270))[:3] == FILL
