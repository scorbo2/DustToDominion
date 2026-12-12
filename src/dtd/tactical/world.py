"""The tactical flight contract (spec 18: Simulation: the flight model).

This module is deliberately pure: no pygame, no I/O, no global state
(spec 18: Entity seam). It imports only ``game_constants`` (for the
mode-invariant flight constants) and the standard library, so the whole
flight model is testable with zero pygame initialization - and hermetic
tests drive these functions directly, one call at a time, with no clock
at all (spec 18: Tick model).

World bounds are PARAMETERS, never module constants: bounds are the one
value that differs between modes (Mode B wraps a fixed design-space
rect; Mode A will have zone rules), so callers supply them and this
module stays mode-agnostic (spec 18: Entity seam).
"""
from __future__ import annotations

from dataclasses import dataclass
from math import cos, hypot, radians, sin

from dtd import game_constants


@dataclass(frozen=True)
class ShipFlightProfile:
    """The sim's complete view of a ship's flight characteristics.

    Units: masses are abstract ship-mass units; accelerations and
    speeds are design px per SIM_STEP; turn rate is degrees per
    SIM_STEP. Deliberately independent of provenance - v1 hard-codes a
    placeholder profile (spec 18: The placeholder profile); the future
    ship loader computes profiles from spec 15 blueprints.
    """

    mass: float        # abstract ship-mass units
    max_thrust: float  # thrust units; accel = max_thrust / mass (px/step^2)
    max_speed: float   # px/step, magnitude-clamped after thrust
    turn_rate: float   # degrees/step while a turn key is held
    friction: float    # per-step velocity retention while coasting,
                       # at SHIP_FRICTION_REFERENCE_MASS (0..1]


@dataclass
class ShipState:
    """One ship's position and velocity, in design space.

    Deliberately NOT frozen (spec 18: Entity seam): the screen holds the
    current instance and swaps in the fresh one ``step_ship`` returns.
    ``angle`` is degrees - 0 = +X (right), positive increases toward +Y
    (clockwise on screen) - and every step normalizes it into
    [0, 360).
    """

    x: float
    y: float
    vx: float
    vy: float
    angle: float


@dataclass(frozen=True)
class FlightIntent:
    """What the player wants this step, decoded at the screen edge.

    The simulation never sees a pygame key code (spec 18: Controls and
    input - decode-at-the-edges): ``turning`` is -1 (left/CCW), 0 (no
    key held, or both turn keys - the screen arbitrates, the sim never
    has to), or +1 (right/CW). Frozen like the profile: the screen
    constructs one per frame from the held keys, and nothing mutates it.
    """

    thrusting: bool
    turning: int


#: The spawn heading: 270° = straight up, already normalized into
#: [0, 360) so the invariant holds from the first frame rather than
#: only after the first rotation step (spec 18: World units and
#: coordinate space).
_INITIAL_HEADING_DEG = 270.0


def initial_ship_state(world_w: float, world_h: float) -> ShipState:
    """A fresh ship at the world center, heading up, at rest.

    Every entry into a mode spawns fresh - there is no persistence and
    no "resume" (spec 18: Screen integration and lifecycle).
    """
    return ShipState(
        x=world_w / 2.0,
        y=world_h / 2.0,
        vx=0.0,
        vy=0.0,
        angle=_INITIAL_HEADING_DEG,
    )


def wrap_position(
    x: float, y: float, world_w: float, world_h: float
) -> tuple[float, float]:
    """The per-axis modulo wrap of Mode B (spec 18: Mode B rules).

    Center-based: each axis wraps independently, so a position exactly
    at the edge goes to 0, negatives come back into range, and any
    out-of-bounds position a future disturbance might produce is
    recovered in one call.
    """
    return x % world_w, y % world_h


def step_ship(
    state: ShipState,
    profile: ShipFlightProfile,
    intent: FlightIntent,
    world_w: float,
    world_h: float,
) -> ShipState:
    """Advance the ship by exactly one SIM_STEP; return a NEW state.

    One step, in order (spec 18: The equations): rotate, thrust-or-coast
    (mutually exclusive per step), integrate, wrap. Pure: the input
    state is never mutated (spec 18: Entity seam - purity is
    load-bearing).
    """
    # 1. Rotate. Python's modulo keeps the result in [0, 360), including
    # crossings in both directions.
    angle = (state.angle + intent.turning * profile.turn_rate) % 360.0

    # 2. Thrust or coast. effective_mass floors the division: spec 15
    # legally defaults mass to 0, so the floor is what keeps the thrust
    # division safe on day one. The clamp is silent by design - the
    # physics loop runs 60 times a second, and per-step warnings are how
    # you train everyone to ignore logs (spec 18: Defensive rules).
    effective_mass = max(profile.mass, game_constants.MIN_SHIP_MASS)
    vx, vy = state.vx, state.vy

    if intent.thrusting:
        accel = profile.max_thrust / effective_mass
        vx += cos(radians(angle)) * accel
        vy += sin(radians(angle)) * accel
        speed = hypot(vx, vy)
        if speed > profile.max_speed:
            # Clamp the magnitude, preserving the velocity direction.
            scale = profile.max_speed / speed
            vx *= scale
            vy *= scale
    else:
        # Mass-scaled coast: multiplicative friction, scaled so heavier
        # ships carry their inertia longer. At SHIP_FRICTION_REFERENCE_MASS
        # the factor is exactly the profile's friction.
        coast = 1.0 - (1.0 - profile.friction) * (
            game_constants.SHIP_FRICTION_REFERENCE_MASS / effective_mass
        )
        coast = min(max(coast, 0.0), 1.0)
        vx *= coast
        vy *= coast
        if hypot(vx, vy) < game_constants.SHIP_STALL_SPEED:
            # Stop cleanly instead of creeping forever.
            vx = 0.0
            vy = 0.0

    # 3. Integrate.
    x = state.x + vx
    y = state.y + vy

    # 4. Wrap (Mode B): per-axis modulo. Mode A's zone rules will
    # replace this step without reworking anything above it.
    x, y = wrap_position(x, y, world_w, world_h)

    return ShipState(x=x, y=y, vx=vx, vy=vy, angle=angle)
