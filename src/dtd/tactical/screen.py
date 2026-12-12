"""The Mode B tactical screen (spec 18: Screen integration and lifecycle).

Mode B is the small-screen arcade mode: the world is exactly one fixed
design-space rectangle (``TACTICAL_MODE_B_WORLD_W`` x
``TACTICAL_MODE_B_WORLD_H``), the ship wraps around all edges, and the
camera never moves. This screen is deliberately thin: input decoding,
the starfield lifecycle, ship drawing, and ESC wiring. The flight model
itself lives in ``dtd.tactical.world`` - pure, pygame-free, and driven
here with exactly one step per ``update()`` (spec 18: Tick model).

There are no widgets on this screen in v1, so no UIManager is needed
yet - the HUD (minimap, scanner) arrives with later docs (spec 18:
Screen integration and lifecycle).

Background: the spec 08 starfield generator, reused exactly as-is. Both
tactical modes offer a starfield background ONLY - never an image
background (spec 18: Background); no ``TACTICAL_*_BACKGROUND_IMAGE_IDS``
exist or are planned.
"""
from __future__ import annotations

import random
from math import cos, radians, sin

import pygame
from loguru import logger

from dtd import game_constants
from dtd.resource_loader import ResourceLoader
from dtd.screens import starfield
from dtd.screens.base import Screen, ScreenAction
from dtd.tactical.world import (
    FlightIntent,
    ShipFlightProfile,
    ShipState,
    initial_ship_state,
    step_ship,
)
from dtd.ui import Scale, Theme


#: The v1 placeholder player-ship profile, assembled ONCE from the
#: PLAYER_SHIP_* constants (spec 18: The placeholder profile). Tests
#: import this object instead of rebuilding a profile from the same
#: constants, so the screen and the tests can never drift into two
#: different placeholder ships.
PLAYER_SHIP_PROFILE = ShipFlightProfile(
    mass=game_constants.PLAYER_SHIP_MASS,
    max_thrust=game_constants.PLAYER_SHIP_MAX_THRUST,
    max_speed=game_constants.PLAYER_SHIP_MAX_SPEED,
    turn_rate=game_constants.PLAYER_SHIP_TURN_RATE_DEG_PER_STEP,
    friction=game_constants.PLAYER_SHIP_FRICTION,
)

#: The arrow keys this screen tracks (spec 18: Controls and input). The
#: Down arrow is deliberately absent: it is unbound in v1 (no reverse
#: thrust or brake). Everything else input-wise is app-level (F11,
#: spec 02) or base-class plumbing (ESC).
_TRACKED_KEYS = frozenset({pygame.K_UP, pygame.K_LEFT, pygame.K_RIGHT})


class TacticalScreen(Screen):
    """Mode B: screen-wrap arcade flight in a fixed design-space world.

    The supplied ``Theme`` is built by main from the latest game config
    right before this screen is instantiated (spec 04, as amended by
    spec 13), like every other screen's. ``rng`` is injected by tests
    for deterministic starfields (the TitleScreen pattern); production
    code passes nothing.

    ESC returns to the Title Screen via the base class's ``_esc_action``
    plumbing (spec 08: Code layout). The mode cannot be lost: there is
    no damage source in v1 (spec 18: Mode B rules).
    """

    _esc_action = ScreenAction.SHOW_TITLE_SCREEN

    def __init__(
        self,
        theme: Theme,
        resource_loader: ResourceLoader,
        rng: random.Random | None = None,
    ) -> None:
        self._theme = theme
        self._resource_loader = resource_loader
        # Lifecycle: every entry into the mode spawns a fresh ship at
        # the world center, facing up, at rest - there is no
        # persistence and no "resume" (spec 18: Screen integration and
        # lifecycle).
        self._ship: ShipState = initial_ship_state(
            game_constants.TACTICAL_MODE_B_WORLD_W,
            game_constants.TACTICAL_MODE_B_WORLD_H,
        )
        # The starfield is generated exactly once (design-space stars,
        # spec 08), so resolution changes never regenerate it.
        self._stars = starfield.generate(
            rng if rng is not None else random.Random()
        )
        # Held-key state, tracked from KEYDOWN/KEYUP events rather than
        # polled from pygame.key, because event injection is what makes
        # it testable (spec 18: Controls and input).
        self._held_keys: set[int] = set()
        # Sprite resolution happens exactly once, on the first draw:
        # the loader's store is fixed for the process lifetime (spec
        # 03), so a later retry cannot find anything new. The outcome
        # (a surface, or None for the fallback) is cached for the
        # screen's lifetime.
        self._sprite: pygame.Surface | None = None
        self._sprite_resolved = False

    def update(self, events: list[pygame.event.Event]) -> None:
        # The three per-frame duties, in the spec's order (spec 18:
        # Screen integration and lifecycle): starfield twinkle, held-key
        # decoding, exactly one flight step.
        starfield.advance(self._stars)
        self._track_held_keys(events)
        self._ship = step_ship(
            self._ship,
            PLAYER_SHIP_PROFILE,
            self._decode_intent(),
            game_constants.TACTICAL_MODE_B_WORLD_W,
            game_constants.TACTICAL_MODE_B_WORLD_H,
        )

    def draw(self, surface: pygame.Surface) -> None:
        # Draw order per spec 18: starfield, then ship. The scale is
        # computed per draw and never cached: an F11 mode switch
        # replaces the display surface, and the screen must follow
        # (spec 18: Controls and input - the F11 invariant).
        scale = Scale(*surface.get_size())
        starfield.draw(self._stars, surface, scale)
        self._resolve_sprite_once()
        if self._sprite is not None:
            self._draw_sprite(surface, scale)
        else:
            self._draw_fallback_ship(surface, scale)

    # -- input (spec 18: Controls and input) ----------------------------

    def _track_held_keys(self, events: list[pygame.event.Event]) -> None:
        """Fold KEYDOWN/KEYUP into the held-key set.

        KEYDOWN auto-repeat is idempotent against a set, and only the
        three tracked keys are stored - everything else is ignored
        here (ESC is base-class, F11 is app-level).
        """
        for event in events:
            if event.type == pygame.KEYDOWN and event.key in _TRACKED_KEYS:
                self._held_keys.add(event.key)
            elif event.type == pygame.KEYUP and event.key in _TRACKED_KEYS:
                self._held_keys.discard(event.key)

    def _decode_intent(self) -> FlightIntent:
        """Decode the held keys into a FlightIntent (decode-at-the-
        edges): the simulation never sees a pygame key code. Both turn
        keys held cancels out (-1 + 1 = 0): the simulation never has to
        arbitrate (spec 18: Controls and input)."""
        turning = 0
        if pygame.K_LEFT in self._held_keys:
            turning -= 1
        if pygame.K_RIGHT in self._held_keys:
            turning += 1
        return FlightIntent(
            thrusting=pygame.K_UP in self._held_keys, turning=turning
        )

    # -- ship rendering (spec 18: Player ship) --------------------------

    def _resolve_sprite_once(self) -> None:
        """Attempt sprite resolution exactly once, on the first draw.

        The outcome is cached for the screen's lifetime: the loader's
        store is fixed for the process lifetime (spec 03), so a retry
        could never find anything new. A miss logs exactly ONE warning
        - this first draw only, never again - and the fallback shape
        takes over: the ship is never invisible. The id is deliberately
        NOT a required resource (spec 03): a missing sprite degrades,
        it does not stop the game.
        """
        if self._sprite_resolved:
            return
        self._sprite_resolved = True
        self._sprite = self._resource_loader.get_converted_image(
            game_constants.PLAYER_SHIP_IMAGE_ID
        )
        if self._sprite is None:
            logger.warning(
                "ship sprite {} did not resolve; drawing the fallback "
                "placeholder shape instead",
                game_constants.PLAYER_SHIP_IMAGE_ID,
            )

    def _draw_sprite(self, surface: pygame.Surface, scale: Scale) -> None:
        """Blit the resolved sprite, scaled then rotated, centered on
        the ship.

        The sprite's native surface dimensions are its design-space
        size: scale FIRST, then rotate, so the rotation resamples at
        the drawn size rather than scaling up a rotated native-size
        surface. The rotation always starts from the freshly scaled
        original - never the previous frame's output (spec 15's
        rotation-mode lesson: no cumulative resampling smear).
        pygame's transform.rotate treats positive angles as
        counter-clockwise, so the clockwise-positive heading draws with
        -angle (spec 15's note).
        """
        assert self._sprite is not None  # the caller resolves first
        drawn_size = (
            max(1, round(self._sprite.get_width() * scale.scale)),
            max(1, round(self._sprite.get_height() * scale.scale)),
        )
        scaled = pygame.transform.scale(self._sprite, drawn_size)
        rotated = pygame.transform.rotate(scaled, -self._ship.angle)
        rect = rotated.get_rect(
            center=(
                int(self._ship.x * scale.scale),
                int(self._ship.y * scale.scale),
            )
        )
        surface.blit(rotated, rect)

    def _draw_fallback_ship(self, surface: pygame.Surface, scale: Scale) -> None:
        """Draw the temporary fallback craft shape.

        An elongated triangle whose CENTROID sits at the ship's world
        position - apex 2/3 of the height along the heading (20px at
        the placeholder dimensions), base 1/3 behind (10px), base width
        perpendicular - so it occupies the same screen region the
        sprite would (spec 18: Player ship). Drawn as a rotated
        polygon: hard edges, no antialiasing, deterministic pixels.
        Strictly temporary: removed once ship loading lands.
        """
        width = game_constants.TACTICAL_FALLBACK_SHIP_WIDTH * scale.scale
        height = game_constants.TACTICAL_FALLBACK_SHIP_HEIGHT * scale.scale
        forward = height * 2.0 / 3.0  # centroid -> apex
        backward = height / 3.0       # centroid -> base
        heading = radians(self._ship.angle)
        ux, uy = cos(heading), sin(heading)  # unit vector along heading
        px, py = -uy, ux                     # perpendicular
        cx = self._ship.x * scale.scale
        cy = self._ship.y * scale.scale
        points = [
            (cx + forward * ux, cy + forward * uy),  # apex
            (
                cx - backward * ux + (width / 2.0) * px,
                cy - backward * uy + (width / 2.0) * py,
            ),
            (
                cx - backward * ux - (width / 2.0) * px,
                cy - backward * uy - (width / 2.0) * py,
            ),
        ]
        pygame.draw.polygon(
            surface,
            game_constants.TACTICAL_FALLBACK_SHIP_FILL_COLOR,
            points,
        )
        pygame.draw.polygon(
            surface,
            game_constants.TACTICAL_FALLBACK_SHIP_OUTLINE_COLOR,
            points,
            width=game_constants.TACTICAL_FALLBACK_SHIP_OUTLINE_WIDTH,
        )
