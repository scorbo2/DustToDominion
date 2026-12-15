"""Unit tests for the tactical flight model (spec 18: Simulation).

``dtd.tactical.world`` is deliberately pygame-free, I/O-free, and
global-free, so every test here drives the pure functions directly - one
call at a time, no clock, no pygame initialization (spec 18: Tick model
- the tests own the timing question entirely). The pygame-side screen
tests live in ``tests/test_tactical_screen.py`` (a later spec 18 dev
stage).
"""
from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError
from math import atan2, degrees, hypot
from pathlib import Path

import pytest

import dtd.tactical.world as world_module
from dtd import game_constants
from dtd.tactical.world import (
    FlightIntent,
    ShipFlightProfile,
    ShipState,
    initial_ship_state,
    step_ship,
    wrap_position,
)

WORLD_W = game_constants.TACTICAL_MODE_B_WORLD_W
WORLD_H = game_constants.TACTICAL_MODE_B_WORLD_H


def _profile(**overrides: float) -> ShipFlightProfile:
    """The placeholder player profile, with named fields overridden."""
    fields: dict[str, float] = {
        "mass": game_constants.PLAYER_SHIP_MASS,
        "max_thrust": game_constants.PLAYER_SHIP_MAX_THRUST,
        "max_speed": game_constants.PLAYER_SHIP_MAX_SPEED,
        "turn_rate": game_constants.PLAYER_SHIP_TURN_RATE_DEG_PER_STEP,
        "friction": game_constants.PLAYER_SHIP_FRICTION,
    }
    fields.update(overrides)
    return ShipFlightProfile(**fields)


def _state(**overrides: float) -> ShipState:
    """A ship at rest mid-world, with named fields overridden."""
    fields: dict[str, float] = {
        "x": WORLD_W / 2.0,
        "y": WORLD_H / 2.0,
        "vx": 0.0,
        "vy": 0.0,
        "angle": 0.0,
    }
    fields.update(overrides)
    return ShipState(**fields)


class TestModuleBoundary:
    def test_worldModule_shouldNotImportPygame_anywhereInItsSource(self) -> None:
        # GIVEN the module's own source, parsed with ast (an in-process
        # sys.modules check cannot work here: the test session imports
        # pygame regardless - spec 18: Testing),
        source = Path(world_module.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = [
            node.module or ""
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        ] + [
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        ]

        # WHEN every import statement in the module is collected,
        # THEN no import resolves to pygame: the flight model stays
        # testable with zero pygame initialization (spec 18: Entity
        # seam).
        assert not [
            name
            for name in imported
            if name == "pygame" or name.startswith("pygame.")
        ], f"world.py imports pygame: {imported}"


class TestThrust:
    def test_stepShip_withThrustAtAngleZero_shouldGrowVxByExactlyThrustOverMass(
        self,
    ) -> None:
        # GIVEN a ship at rest facing +X and the placeholder profile,
        profile = _profile()
        state = _state(angle=0.0)
        expected_accel = profile.max_thrust / profile.mass

        # WHEN one thrust step runs,
        result = step_ship(
            state, profile, FlightIntent(thrusting=True, turning=0), WORLD_W, WORLD_H
        )

        # THEN vx grows by exactly thrust/mass - cos 0 and sin 0 are
        # exact floats, so the per-step delta is exact at this heading
        # (non-axis-aligned headings carry ~1e-16 cruft in the
        # perpendicular component, so exactness is pinned only here;
        # spec 18: Testing), and vy is untouched:
        assert result.vx == expected_accel
        assert result.vy == 0.0

    def test_stepShip_withThrustAtAngle270_shouldAccelerateUpward(self) -> None:
        # GIVEN a ship at rest facing up (270°),
        profile = _profile()
        state = _state(angle=270.0)

        # WHEN one thrust step runs,
        result = step_ship(
            state, profile, FlightIntent(thrusting=True, turning=0), WORLD_W, WORLD_H
        )

        # THEN vy grows negative (up on a +Y-down screen) - sin(270°)
        # is exactly -1.0 - while vx carries only float cruft:
        assert result.vy == -(profile.max_thrust / profile.mass)
        assert abs(result.vx) < 1e-12

    def test_stepShip_withDoubledMass_shouldHalveThePerStepAcceleration(
        self,
    ) -> None:
        # GIVEN two profiles differing only in mass (1x and 2x),
        profile_light = _profile()
        profile_heavy = _profile(mass=profile_light.mass * 2.0)
        intent = FlightIntent(thrusting=True, turning=0)

        # WHEN each steps one thrust step from rest at angle 0,
        accel_light = step_ship(_state(angle=0.0), profile_light, intent, WORLD_W, WORLD_H).vx
        accel_heavy = step_ship(_state(angle=0.0), profile_heavy, intent, WORLD_W, WORLD_H).vx

        # THEN the heavier ship accelerates at half the rate - mass
        # divides thrust (spec 18: Mass as a contributing factor):
        assert accel_heavy == pytest.approx(accel_light / 2.0)

    def test_stepShip_withDoubledThrust_shouldDoubleThePerStepAcceleration(
        self,
    ) -> None:
        # GIVEN two profiles differing only in thrust (1x and 2x),
        profile_weak = _profile()
        profile_strong = _profile(max_thrust=profile_weak.max_thrust * 2.0)
        intent = FlightIntent(thrusting=True, turning=0)

        # WHEN each steps one thrust step from rest at angle 0,
        accel_weak = step_ship(_state(angle=0.0), profile_weak, intent, WORLD_W, WORLD_H).vx
        accel_strong = step_ship(_state(angle=0.0), profile_strong, intent, WORLD_W, WORLD_H).vx

        # THEN doubling thrust doubles the acceleration:
        assert accel_strong == pytest.approx(accel_weak * 2.0)

    def test_stepShip_withMassBelowFloor_shouldClampToFloor_neverDivides(
        self,
    ) -> None:
        # GIVEN profiles whose mass is below MIN_SHIP_MASS - including
        # spec 15's legal default of 0 and a defensive negative value
        # (spec 18: Defensive rules),
        intent = FlightIntent(thrusting=True, turning=0)
        expected_accel = (
            game_constants.PLAYER_SHIP_MAX_THRUST / game_constants.MIN_SHIP_MASS
        )
        for mass in (0.0, -5.0, game_constants.MIN_SHIP_MASS / 2.0):
            # WHEN one thrust step runs,
            result = step_ship(
                _state(angle=0.0), _profile(mass=mass), intent, WORLD_W, WORLD_H
            )
            # THEN no exception was raised and the acceleration equals
            # max_thrust / MIN_SHIP_MASS exactly (the floor, not the
            # handed mass, divides):
            assert result.vx == expected_accel

    def test_stepShip_withAnyNumberOfThrustSteps_shouldNeverExceedMaxSpeed(
        self,
    ) -> None:
        # GIVEN a ship thrusting from rest on a diagonal heading,
        profile = _profile()
        intent = FlightIntent(thrusting=True, turning=0)
        state = _state(angle=45.0)
        speeds: list[float] = []

        # WHEN it thrusts for far more steps than the clamp needs,
        for _ in range(100):
            state = step_ship(state, profile, intent, WORLD_W, WORLD_H)
            speeds.append(hypot(state.vx, state.vy))

        # THEN the speed never exceeds max_speed, the clamp preserves
        # the heading (the velocity direction is unchanged by clamping -
        # it stays on the 45° ray), and the speed reaches the clamp:
        assert all(speed <= profile.max_speed for speed in speeds)
        assert speeds[-1] == pytest.approx(profile.max_speed)
        heading = degrees(atan2(state.vy, state.vx))
        assert heading == pytest.approx(45.0, abs=1e-9)

    def test_stepShip_withThrustFromRest_shouldGrowSpeedEveryStep_untilTheClamp(
        self,
    ) -> None:
        # GIVEN a ship at rest on a fixed heading,
        profile = _profile()
        intent = FlightIntent(thrusting=True, turning=0)
        state = _state(angle=0.0)
        previous_speed = 0.0

        # WHEN it thrusts step after step,
        for _ in range(100):
            state = step_ship(state, profile, intent, WORLD_W, WORLD_H)
            speed = hypot(state.vx, state.vy)
            # THEN thrust frames apply NO friction: the speed strictly
            # grows each step until the clamp engages (the qualifier
            # matters only for thrust against an existing velocity -
            # covered by the deceleration test below):
            if previous_speed < profile.max_speed:
                assert speed > previous_speed
            previous_speed = speed

    def test_stepShip_withThrustAgainstExistingVelocity_shouldDecelerateNewtonianNoFriction(
        self,
    ) -> None:
        # GIVEN a ship moving along +X, spun to face 180° so it thrusts
        # against its own velocity,
        profile = _profile()
        start_vx = 1.0
        state = _state(angle=180.0, vx=start_vx)

        # WHEN one thrust step runs,
        result = step_ship(
            state, profile, FlightIntent(thrusting=True, turning=0), WORLD_W, WORLD_H
        )

        # THEN vx decreases by exactly the acceleration - Newtonian
        # deceleration, not friction (a coast step would have multiplied
        # by the friction factor instead; spec 18: Testing). cos(180°)
        # is exactly -1.0, so the delta is exact:
        assert result.vx == start_vx - profile.max_thrust / profile.mass
        # ...and sin carries only ~1e-16 cruft into vy:
        assert abs(result.vy) < 1e-12


class TestCoast:
    def test_stepShip_coastingAtReferenceMass_shouldApplyProfileFrictionExactly(
        self,
    ) -> None:
        # GIVEN a profile at SHIP_FRICTION_REFERENCE_MASS and a ship
        # coasting with velocity,
        profile = _profile()
        assert profile.mass == game_constants.SHIP_FRICTION_REFERENCE_MASS
        state = _state(vx=4.0, vy=-3.0)

        # WHEN one coast step runs,
        result = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=0), WORLD_W, WORLD_H
        )

        # THEN the velocity is exactly friction-scaled - at the
        # reference mass the mass-scaled coast factor IS the profile's
        # friction, bit for bit (spec 18: Testing):
        assert result.vx == state.vx * profile.friction
        assert result.vy == state.vy * profile.friction

    def test_stepShip_coasting_heavierShipsGlideLonger_lighterShipsStopSooner(
        self,
    ) -> None:
        # GIVEN three ships with identical velocity and friction but
        # different masses (half, reference, double),
        reference_mass = game_constants.SHIP_FRICTION_REFERENCE_MASS
        coast_steps = 10
        speeds: dict[str, float] = {}
        for name, mass in (
            ("light", reference_mass / 2.0),
            ("reference", reference_mass),
            ("heavy", reference_mass * 2.0),
        ):
            profile = _profile(mass=mass)
            state = _state(vx=4.0)
            for _ in range(coast_steps):
                state = step_ship(
                    state,
                    profile,
                    FlightIntent(thrusting=False, turning=0),
                    WORLD_W,
                    WORLD_H,
                )
            speeds[name] = state.vx

        # THEN over the same coast steps the heavier ship retains more
        # speed (its coast factor is closer to 1 - it glides longer)
        # and the lighter ship retains less (spec 18: Mass as a
        # contributing factor), with the factors exactly as the equation
        # says at the placeholder friction: 0.5x -> 0.96, 1x -> 0.98,
        # 2x -> 0.99:
        assert speeds["heavy"] > speeds["reference"] > speeds["light"]
        assert speeds["light"] == pytest.approx(4.0 * 0.96**coast_steps)
        assert speeds["reference"] == pytest.approx(4.0 * 0.98**coast_steps)
        assert speeds["heavy"] == pytest.approx(4.0 * 0.99**coast_steps)

    def test_stepShip_withAbsurdFrictionMass_shouldClampCoastFactorIntoUnitInterval(
        self,
    ) -> None:
        # GIVEN an absurd combination - friction 0 at the minimum mass
        # would compute a coast factor of -9 unclamped (spec 18:
        # Defensive rules / Testing),
        profile = _profile(mass=game_constants.MIN_SHIP_MASS, friction=0.0)
        state = _state(vx=2.0, vy=1.0)

        # WHEN it coasts,
        for _ in range(5):
            state = step_ship(
                state, profile, FlightIntent(thrusting=False, turning=0), WORLD_W, WORLD_H
            )

        # THEN the factor clamps into [0.0, 1.0]: the velocity stops
        # cleanly and never sign-flips or inverts:
        assert state.vx == 0.0
        assert state.vy == 0.0

        # AND the mirror absurdity - friction above the documented
        # (0..1] domain - clamps the other way: the factor pins at 1.0
        # and the ship keeps its velocity instead of gaining energy:
        overfriction = _profile(mass=game_constants.MIN_SHIP_MASS, friction=1.5)
        state = _state(vx=2.0)
        for _ in range(5):
            state = step_ship(
                state,
                overfriction,
                FlightIntent(thrusting=False, turning=0),
                WORLD_W,
                WORLD_H,
            )
        assert state.vx == 2.0

    def test_stepShip_coastingBelowStallSpeed_shouldSnapToZeroExactly(self) -> None:
        # GIVEN a coasting ship whose speed is already below
        # SHIP_STALL_SPEED,
        profile = _profile()
        stall = game_constants.SHIP_STALL_SPEED
        state = _state(vx=stall * 0.5)

        # WHEN one coast step runs (friction-scaled, still below the
        # stall speed),
        result = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=0), WORLD_W, WORLD_H
        )

        # THEN the velocity snaps to exactly (0.0, 0.0) - a clean stop
        # instead of creeping forever (spec 18: The equations):
        assert result.vx == 0.0
        assert result.vy == 0.0

    def test_stepShip_coastingFromMaxSpeed_shouldComeToRestWithinBoundedSteps(
        self,
    ) -> None:
        # GIVEN the placeholder profile at max speed,
        profile = _profile()
        state = _state(vx=profile.max_speed)

        # WHEN it coasts until the stall snap,
        steps = 0
        while (state.vx != 0.0 or state.vy != 0.0) and steps < 10_000:
            state = step_ship(
                state, profile, FlightIntent(thrusting=False, turning=0), WORLD_W, WORLD_H
            )
            steps += 1

        # THEN it comes to rest within a bounded number of steps - the
        # ~250-step glide at the placeholder values (measured: 252
        # decay steps plus the snap, ~4.2 seconds), with a generous
        # ceiling so constant tuning does not break the test (spec 18:
        # Feel note):
        assert state.vx == 0.0
        assert state.vy == 0.0
        assert steps <= 400

    def test_stepShip_releasingThrust_shouldPreserveVelocityAndCoastFromThere(
        self,
    ) -> None:
        # GIVEN a ship that has been thrusting from rest,
        profile = _profile()
        state = _state(angle=0.0)
        for _ in range(5):
            state = step_ship(
                state, profile, FlightIntent(thrusting=True, turning=0), WORLD_W, WORLD_H
            )
        velocity_at_release = (state.vx, state.vy)

        # WHEN the thrust key is released,
        result = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=0), WORLD_W, WORLD_H
        )

        # THEN the current velocity is preserved - it neither resets
        # nor keeps accelerating - and coasting begins on this very
        # step (friction-scaled, well clear of the stall snap):
        assert result.vx == velocity_at_release[0] * profile.friction
        assert result.vy == velocity_at_release[1] * profile.friction
        assert result.vx > 0.0


class TestRotation:
    def test_stepShip_withRightTurnIntent_shouldAdvanceAngleByTurnRatePerStep(
        self,
    ) -> None:
        # GIVEN a ship facing +X,
        profile = _profile()
        state = _state(angle=0.0)
        intent = FlightIntent(thrusting=False, turning=1)

        # WHEN it turns for several steps,
        for expected in (
            profile.turn_rate,
            2 * profile.turn_rate,
            3 * profile.turn_rate,
        ):
            state = step_ship(state, profile, intent, WORLD_W, WORLD_H)
            # THEN the angle advances by turn_rate per step (right held
            # = clockwise = increasing angle on a +Y-down screen):
            assert state.angle == pytest.approx(expected)

    def test_stepShip_withRightTurnIntent_crossing360_shouldWrapToZero(self) -> None:
        # GIVEN a ship 5° short of a full circle at the placeholder
        # turn rate,
        profile = _profile()
        state = _state(angle=355.0)

        # WHEN one right-turn step runs,
        state = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=1), WORLD_W, WORLD_H
        )

        # THEN the angle comes back at exactly 0 - an angle crossing
        # 360 mirrors Python modulo semantics, pinned not assumed (spec
        # 18: Testing):
        assert state.angle == 0.0

    def test_stepShip_withLeftTurnIntent_shouldRetreatAngle_andWrapBelowZero(
        self,
    ) -> None:
        # GIVEN a ship facing 2.5° (half a turn rate above +X),
        profile = _profile()
        state = _state(angle=2.5)

        # WHEN one left-turn step runs,
        state = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=-1), WORLD_W, WORLD_H
        )

        # THEN the angle retreats by turn_rate and wraps below zero
        # into the top of the range - the mirror of the 360° crossing:
        assert state.angle == pytest.approx(357.5)

    def test_stepShip_withNoTurnIntent_shouldLeaveAngleUnchanged(self) -> None:
        # GIVEN a ship at an arbitrary normalized angle (both turn keys
        # held arrives here as turning 0 - the screen arbitrates, the
        # sim never has to),
        profile = _profile()
        state = _state(angle=123.456)

        # WHEN a step runs with no turn input,
        result = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=0), WORLD_W, WORLD_H
        )

        # THEN the angle is unchanged, and a ship at rest stays put:
        assert result.angle == 123.456
        assert (result.x, result.y) == (state.x, state.y)

    def test_stepShip_rotationStopsImmediatelyOnRelease_noResidualRotation(
        self,
    ) -> None:
        # GIVEN a ship that has been turning right,
        profile = _profile()
        state = _state(angle=0.0)
        state = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=1), WORLD_W, WORLD_H
        )

        # WHEN the turn key is released (turning intent 0),
        released = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=0), WORLD_W, WORLD_H
        )

        # THEN rotation stops immediately - there is no rotational
        # inertia in v1 (spec 18: The equations):
        assert released.angle == state.angle

    def test_stepShip_angleStaysInRange_acrossAnyTurningSequence(self) -> None:
        # GIVEN a deterministic sequence of turning intents in both
        # directions (no randomness anywhere in v1 - spec 18: Defensive
        # rules),
        profile = _profile()
        state = _state(angle=358.0)
        intents = (1, -1, 0, 1, 1, -1, -1, 0)

        # WHEN it turns through many steps,
        for turning in intents * 20:
            state = step_ship(
                state,
                profile,
                FlightIntent(thrusting=False, turning=turning),
                WORLD_W,
                WORLD_H,
            )
            # THEN the [0, 360) invariant holds every step:
            assert 0.0 <= state.angle < 360.0


class TestIntegration:
    def test_stepShip_shouldMovePositionByExactlyTheVelocity(self) -> None:
        # GIVEN a ship mid-world (so the wrap cannot interfere) with a
        # velocity,
        profile = _profile()
        state = _state(x=100.0, y=100.0, vx=2.0, vy=-1.0)

        # WHEN one coast step runs,
        result = step_ship(
            state, profile, FlightIntent(thrusting=False, turning=0), WORLD_W, WORLD_H
        )

        # THEN the position moved by exactly the step's velocity:
        assert result.x == state.x + result.vx
        assert result.y == state.y + result.vy


class TestWrap:
    def test_wrapPosition_shouldWrapEachAxisIndependently(self) -> None:
        # GIVEN positions past one edge but inside the other,
        # THEN each axis wraps on its own (spec 18: Mode B rules):
        assert wrap_position(WORLD_W + 10.0, 500.0, WORLD_W, WORLD_H) == (10.0, 500.0)
        assert wrap_position(500.0, WORLD_H + 10.0, WORLD_W, WORLD_H) == (500.0, 10.0)

    def test_wrapPosition_withPositionExactlyAtEdge_shouldWrapToZero(self) -> None:
        # THEN a position exactly at the world edge wraps to 0:
        assert wrap_position(WORLD_W, WORLD_H, WORLD_W, WORLD_H) == (0.0, 0.0)

    def test_wrapPosition_withNegativePosition_shouldWrapIntoRange(self) -> None:
        # THEN negative positions wrap into range:
        assert wrap_position(-1.0, -0.5, WORLD_W, WORLD_H) == (
            WORLD_W - 1.0,
            WORLD_H - 0.5,
        )

    def test_wrapPosition_withFarOutOfRangePosition_shouldRecoverInOneCall(
        self,
    ) -> None:
        # GIVEN a position far outside the world (a simulated resize
        # disturbance - spec 18: Testing),
        # WHEN it wraps,
        x, y = wrap_position(5000.0, -3000.0, WORLD_W, WORLD_H)
        # THEN it is recovered into range in one call:
        assert 0.0 <= x < WORLD_W
        assert 0.0 <= y < WORLD_H

    def test_stepShip_afterAnySequenceOfSteps_positionAlwaysStaysInWorld(self) -> None:
        # GIVEN a ship starting near the right edge, thrusting hard
        # through a turning spiral,
        profile = _profile()
        state = _state(x=WORLD_W - 20.0, y=10.0, angle=0.0)
        intents = (
            FlightIntent(thrusting=True, turning=1),
            FlightIntent(thrusting=True, turning=-1),
            FlightIntent(thrusting=True, turning=0),
        )

        # WHEN it flies for many steps,
        for index in range(500):
            state = step_ship(
                state, profile, intents[index % len(intents)], WORLD_W, WORLD_H
            )
            # THEN the position is inside the world per axis, every
            # step (the wrap recovers any crossing):
            assert 0.0 <= state.x < WORLD_W
            assert 0.0 <= state.y < WORLD_H


class TestPurity:
    def test_stepShip_shouldNeverMutateTheStateItIsHanded(self) -> None:
        # GIVEN a ship state,
        profile = _profile()
        state = _state(x=100.0, y=100.0, vx=1.0, vy=1.0, angle=45.0)
        snapshot = (state.x, state.y, state.vx, state.vy, state.angle)

        # WHEN a step runs,
        result = step_ship(
            state, profile, FlightIntent(thrusting=True, turning=1), WORLD_W, WORLD_H
        )

        # THEN the input is unchanged and the returned state is a
        # distinct object (spec 18: Entity seam - purity is
        # load-bearing):
        assert (state.x, state.y, state.vx, state.vy, state.angle) == snapshot
        assert result is not state


class TestInitialState:
    def test_initialShipState_shouldProduceWorldCenterFacingUpAtRest(self) -> None:
        # GIVEN the world dimensions,
        # WHEN the factory runs,
        state = initial_ship_state(WORLD_W, WORLD_H)
        # THEN the ship starts at the world center, heading 270°
        # (straight up - already normalized into [0, 360), so the
        # invariant holds from the first frame), at zero velocity (spec
        # 18: World units and coordinate space):
        assert state.x == WORLD_W / 2.0
        assert state.y == WORLD_H / 2.0
        assert state.vx == 0.0
        assert state.vy == 0.0
        assert state.angle == 270.0
        assert 0.0 <= state.angle < 360.0


class TestValueObjects:
    def test_shipFlightProfile_fieldAssignment_shouldRaise(self) -> None:
        # GIVEN a profile,
        profile = _profile()
        # THEN assigning to a field raises - the contract is a frozen
        # value object (spec 18: ShipFlightProfile):
        with pytest.raises(FrozenInstanceError):
            profile.mass = 2.0

    def test_flightIntent_fieldAssignment_shouldRaise(self) -> None:
        # GIVEN an intent,
        intent = FlightIntent(thrusting=True, turning=1)
        # THEN assigning to a field raises too (spec 18: Entity seam):
        with pytest.raises(FrozenInstanceError):
            intent.thrusting = False


class TestConstants:
    def test_placeholderProfileConstants_shouldReproduceTheTargetNumbers(
        self,
    ) -> None:
        # GIVEN the tuning targets spec 18 pins,
        # THEN every constant carries its spec value - the numbers the
        # feel notes and the test expectations above are built on:
        assert game_constants.PLAYER_SHIP_MASS == 1.0
        assert game_constants.PLAYER_SHIP_MAX_THRUST == 0.3
        assert game_constants.PLAYER_SHIP_MAX_SPEED == 8.0
        assert game_constants.PLAYER_SHIP_TURN_RATE_DEG_PER_STEP == 5.0
        assert game_constants.PLAYER_SHIP_FRICTION == 0.98
        assert game_constants.SHIP_STALL_SPEED == 0.05
        assert game_constants.MIN_SHIP_MASS == 0.1
        assert game_constants.SHIP_FRICTION_REFERENCE_MASS == 1.0

    def test_modeBWorldConstants_shouldMatchTheFixedDesignRect(self) -> None:
        # Mode B's world is exactly the fixed design-space rect (spec
        # 18: World units): resolution-independent by construction.
        assert game_constants.TACTICAL_MODE_B_WORLD_W == game_constants.DESIGN_W
        assert game_constants.TACTICAL_MODE_B_WORLD_H == game_constants.DESIGN_H
        assert (
            game_constants.TACTICAL_MODE_B_WORLD_W,
            game_constants.TACTICAL_MODE_B_WORLD_H,
        ) == (1920, 1080)

    def test_playerShipImageId_shouldComposeFromShipResourceIdPrefix(self) -> None:
        # GIVEN the sanctioned ships/ prefix and the placeholder sprite
        # id (spec 04: Core UI Resources, added by spec 18),
        # THEN the constant composes from the prefix constant, never a
        # hard-coded prefix string (the spec 03 conformance pattern):
        assert game_constants.PLAYER_SHIP_IMAGE_ID == (
            f"{game_constants.SHIP_RESOURCE_ID_PREFIX}player/player.png"
        )
        assert game_constants.PLAYER_SHIP_IMAGE_ID.startswith(
            game_constants.SHIP_RESOURCE_ID_PREFIX
        )

    def test_fallbackShipConstants_shouldMatchTheSpecTable(self) -> None:
        # The fallback triangle's dimensions and colors (spec 18:
        # Player ship) - plain tuples, because game_constants stays
        # pygame-free:
        assert game_constants.TACTICAL_FALLBACK_SHIP_WIDTH == 20
        assert game_constants.TACTICAL_FALLBACK_SHIP_HEIGHT == 30
        assert game_constants.TACTICAL_FALLBACK_SHIP_OUTLINE_WIDTH == 2
        assert game_constants.TACTICAL_FALLBACK_SHIP_FILL_COLOR == (200, 200, 200)
        assert game_constants.TACTICAL_FALLBACK_SHIP_OUTLINE_COLOR == (255, 255, 255)
