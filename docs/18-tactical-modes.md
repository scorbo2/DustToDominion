---
description: Specifies the shared tactical-mode simulation contract and Mode B, the first playable tactical mode - screen-wrap arcade flight in a fixed design-space world.
status: proposed
---

# Tactical modes

This doc describes a simulation that consumes a small *flight profile
contract*, not a fully-specified ship, so the tactical modes can land
before the ship loader, ship stats, and game objects do.

The game will eventually have two distinct tactical modes, referred
to in this doc as "Mode A" and "Mode B". Both offer a
top-down view of the player's ship on a 2D plane; the player steers and
thrusts; other game objects (asteroids, non-player ships) will exist on
the same plane. There is no toggling between modes - the two modes are
completely separate, but they share a common simulation code base that
can drive either mode.

**Scope of this doc:** the shared simulation contract (world units, tick
model, flight model, entity seam) plus **Mode B**, the first mode to be
implemented. Mode B is the small-screen arcade mode: the world is exactly
one fixed design-space rectangle, the ship wraps around all edges, and
the camera never moves.

**Explicitly out of scope (deferred to future spec docs):**

- Mode A: a large bounded "zone" with hard walls, parallax scrolling,
  zoom in/out, and the minimap. Mode A will need its own doc (and, for
  parallax, an amendment to the spec 08 starfield - noted there, not here).
- A minimap configuration key (`minimap.opacity`): this belongs to the
  future Mode A / minimap doc along with the minimap widget itself.
- Game objects of any kind: asteroids, NPC ships, mineral clouds,
  projectiles. Asteroid spec lands after this doc, against a simulation
  that exists.
- Weapons, collectors, fuel, armor, shields, damage, and ship death
  (future spec docs). There is no damage source in v1, so the mode
  cannot be "lost" - it ends only by ESC or window close.
- Loading ships from disk (spec 15's sidecar Json). The v1 flight profile
  is hard-coded; the future ship loader doc derives profiles from
  blueprints. The spec 15 format is already forward-compatible with this
  (it preserves unknown keys, and already carries `mass` and per-port
  `level`), so nothing in spec 15 needs rework now.
- Persistence of tactical state. Every entry into Mode B
  spawns a fresh ship.
- Gamepad input. The codebase has no gamepad plumbing yet (spec 03
  tolerates joystick-module failures as unrelated), so v1 is keyboard
  only.

The names "Mode A" and "Mode B" are placeholders (these names
will do for now). The code layout below is deliberately mode-neutral
wherever possible, so a future rename is an amendment, not a migration.

## Additional dependencies

None.

## Amendments to previous spec docs

Per docs/README.md, stage 1 of the Dev plan below implements these
amendments; the amended docs are updated in place and retain their
current status.

### Amendment 1: spec 08 (Title Screen) - a temporary Mode B entry button

**What must change:**

- The Title Screen menu gains a third Button widget, placed above the
  Options button (Options stays above Exit Game):
  - Labeled from the language key `title_screen.tactical_mode_b`
    (constant `TACTICAL_MODE_B_LABEL`; spec 16 key resolution).
  - On click, it records `ScreenAction.SHOW_TACTICAL_MODE_B_SCREEN`.
  - Same widget geometry as the other menu options
    (`MENU_OPTION_WIDTH` x `MENU_OPTION_HEIGHT`, border
    `MENU_OPTION_BORDER_WIDTH`, spacing `MENU_OPTION_SPACING`); the
    existing centered-column layout already scales to any button count.
- `ScreenAction` (src/dtd/screens/base.py, specified in spec 08) gains
  the member `SHOW_TACTICAL_MODE_B_SCREEN = 4`.
- The main-loop dispatch table (spec 08: Integration with the main game
  loop, as amended by spec 13) gains an entry mapping
  `SHOW_TACTICAL_MODE_B_SCREEN` to a factory that constructs a fresh
  `TacticalScreen` (this doc: Screen integration) with a Theme built
  from the latest config, mirroring every existing factory.
- Spec 08's "This spec currently defines two menu options" wording is
  amended to three, citing this doc.

**Why:** Mode B is the first playable slice of the tactical modes, and
it needs an entry point that exists today. This button is explicitly
temporary: the eventual flow gives the player options and a ship choice
before launch (a follow-up spec), but for development and playtesting
the button jumps straight into Mode B.

**New tests:** the Amendment bullets under Testing (title screen button
count/order/label/click, enum member, dispatch wiring, language keys).

**Staging note:** the dispatch entry cannot be added until
`TacticalScreen` exists (Dev plan stage 3). Between stages 1 and 3,
clicking the button exercises the main loop's existing "unhandled
ScreenAction" log path - a known, accepted interim state, not a bug to
fix.

### Amendment 2: spec 04 (Core UI Resources) - ship sprite resource id

**What must change:** the Core UI Resources table in spec 04 gains one
row:

| Constant name | Constant value | Purpose |
| --- | --- | --- |
| `PLAYER_SHIP_IMAGE_ID` | `"ships/player/player.png"` | Ship sprite resource ID the tactical modes need for the MVP player ship (spec 18). |

This key is temporary, for testing of the v1 tactical mode.
It will be removed once ship loading lands.

The table is the project's canonical resource-id registry, and this doc
must reference the id by constant name, never by raw string.

**Why:** the tactical screen needs a ship sprite, and the spec 03
resource-prefix convention reserves `ships/` for ship art ("Ship and NPC
art live under `ships/` and `npc/`, deliberately outside" the
`graphics/` prefix - see `SHIP_RESOURCE_ID_PREFIX`). The on-disk
structure is provisional: `ships/<name>/<name>.png` colocates sprite and
sidecar exactly as spec 15's example does (`resources/ships/viper/viper.png`),
so art created with the ship editor drops straight into the future ship
loader. The future ship-loading doc confirms or amends the structure;
this row does not preempt it.

PNG only, deliberately: unlike the spec 04 screen-background pattern,
this id has no `.jpg`/`.jpeg` candidates and is a single string, not a
tuple - JPEG carries no alpha channel, and a ship sprite needs
transparency.

**New tests:** a constants pin that `PLAYER_SHIP_IMAGE_ID` is composed
from `SHIP_RESOURCE_ID_PREFIX` (the spec 03 conformance pattern), plus
the sprite-resolution tests under Testing.

### Language keys (spec 16)

New key, added to both shipped language resources:

- `title_screen.tactical_mode_b`:
  - en-us: `"Tactical Mode B"`
  - de: `"Taktischer Modus B"`

## Configuration

This document does not introduce any new top-level game configuration
keys. (The old draft's `minimap.opacity` key is deferred with the
minimap itself - see Scope.)

## World units and coordinate space

- **World coordinates are design pixels** (spec 04: Widget coordinates),
  with the origin at the top-left of the world, +X right, +Y down. Every
  downstream calculation - wrap, rendering, and (in Mode A, later) the
  camera and minimap - hangs off this, so it is pinned here.
- **Mode B's world is a fixed design-space rect**: `DESIGN_W` x
  `DESIGN_H` (1920x1080), exposed as `TACTICAL_MODE_B_WORLD_W` /
  `TACTICAL_MODE_B_WORLD_H`. It is resolution-independent: changing the
  window resolution (or F11 fullscreen, spec 02) scales the drawing,
  never the playfield - the world does not become "whatever the window
  happens to be".
- **Speeds are design px per `SIM_STEP`** (`SIM_STEP = 1/60` s, spec 00).
  "Per step" and "per frame" are the same thing at the locked 60 FPS;
  the honest name is per-step, because the fixed-step accumulator belongs
  to the test harness, not to game code.
- **Angles are degrees. 0° = +X (right); positive angles increase toward
  +Y (down on screen), i.e. clockwise on screen.** Ship sprites and the
  fallback shape face +X at 0° rotation. A ship whose art faces some
  other direction is a future ship-loader concern (a per-art orientation
  offset), not something v1 patches silently.
- The ship starts every session at the world center, heading 270°
  (= -90°, up), velocity zero. The factory emits the normalized angle,
  so the [0, 360) invariant holds from the first frame rather than only
  after the first rotation step.

## Tick model

- The simulation advances **exactly one `SIM_STEP` per rendered frame**:
  `TacticalScreen.update()` performs one flight step per call, and the
  main loop calls `update()` once per frame (spec 04 loop, as amended by
  specs 08/13).
- If a frame overruns its 16.7 ms budget, the simulation simply runs
  fewer steps per wall-clock second - the sim slows down. There is no
  catch-up loop. This is a real, accepted limitation of the
  render-paced design, and it is the reason wall-clock-based stepping is
  banned: hermetic tests drive `step_ship` directly, one call at a time,
  with no clock at all.
- Tests own the accumulator question entirely: they call the pure flight
  functions in a loop and assert on state, per spec 00's simulation-mode
  convention.

## Simulation: the flight model

The flight model presented here is a minimal version of exactly the desired feel:
rotate, thrust or coast, integrate, wrap.
Ship mass is layered on top as a contributing factor. (Heavier ships
should "feel" heavier - slower acceleration, longer coast-to-stop time).

### ShipFlightProfile: the contract

The simulation's complete view of a ship's flight characteristics is a
frozen value object. It is deliberately independent of how the numbers
are derived: v1 hard-codes a placeholder profile; the future ship loader
computes profiles from spec 15 blueprints (plus upgrades and crew); the
simulation only ever sees this object.

```python
@dataclass(frozen=True)
class ShipFlightProfile:
    """The sim's complete view of a ship's flight characteristics.

    Units: masses are abstract ship-mass units; accelerations and
    speeds are design px per SIM_STEP; turn rate is degrees per
    SIM_STEP. Deliberately independent of provenance - see spec 18.
    """

    mass: float        # abstract ship-mass units
    max_thrust: float  # thrust units; accel = max_thrust / mass (px/step^2)
    max_speed: float   # px/step, magnitude-clamped after thrust
    turn_rate: float   # degrees/step while a turn key is held
    friction: float    # per-step velocity retention while coasting,
                       # at SHIP_FRICTION_REFERENCE_MASS (0..1]
```

### The placeholder profile (v1)

The MVP player ship is a hard-coded placeholder. The values are chosen
so that, at the reference mass, the simulation provides a ready-made
acceptance target for "does the flight model feel right":

| Constant | Value | Notes |
| --- | --- | --- |
| `PLAYER_SHIP_MASS` | 1.0 | (equals `SHIP_FRICTION_REFERENCE_MASS`) |
| `PLAYER_SHIP_MAX_THRUST` | 0.3 | `PLAYER_ACCELERATION = 0.3` px/frame² |
| `PLAYER_SHIP_MAX_SPEED` | 8.0 | `PLAYER_MAX_SPEED = 8.0` px/frame |
| `PLAYER_SHIP_TURN_RATE_DEG_PER_STEP` | 5.0 | `PLAYER_ROTATION_SPEED = 5.0` °/frame |
| `PLAYER_SHIP_FRICTION` | 0.98 | `PLAYER_FRICTION = 0.98` /frame |
| `SHIP_STALL_SPEED` | 0.05 | `PLAYER_STALL_SPEED = 0.05` px/frame |

All of these are placeholder tuning values until the future ship-stats
doc lands; they are named constants in `game_constants.py`, never
magic numbers in code. Note the zero-mass story: spec 15's editor
defaults `mass` to 0, which would be a divide-by-zero on day one. The
MVP sidesteps this by hard-coding a valid nonzero mass; the sim 
still clamps defensively (below), and the future ship loader must
validate mass at load time (spec 15 precedent: "Warning: ship has no mass!").

### Global flight constants

| Constant | Value | Purpose |
| --- | --- | --- |
| `MIN_SHIP_MASS` | 0.1 | Defensive floor for any mass the sim is handed (division safety only; well below any plausible ship). |
| `SHIP_FRICTION_REFERENCE_MASS` | 1.0 | The mass at which a profile's `friction` applies unmodified. The tuning baseline: at this mass the coast behavior is a fine baseline starting point that can be tuned. |

### The equations

One step, in order (rotate, then thrust-or-coast -
the two are mutually exclusive per step, then integrate, then wrap):

```text
# 1. Rotate. `turning` is -1 (left/CCW), 0, or +1 (right/CW), decoded
#    from held keys by the screen. Release stops rotation immediately;
#    there is no rotational inertia in v1.
angle = (angle + turning * turn_rate) mod 360      # result stays in [0, 360)

# 2. Thrust or coast.
effective_mass = max(mass, MIN_SHIP_MASS)

if thrusting:
    accel = max_thrust / effective_mass            # px/step^2 along heading
    vx += cos(radians(angle)) * accel
    vy += sin(radians(angle)) * accel
    if hypot(vx, vy) > max_speed:                  # clamp magnitude,
        scale = max_speed / hypot(vx, vy)          # preserve heading
        vx *= scale; vy *= scale
else:
    # Mass-scaled coast: multiplicative friction,
    # scaled so heavier ships carry their inertia longer.
    coast = 1 - (1 - friction) * (SHIP_FRICTION_REFERENCE_MASS / effective_mass)
    coast = clamp(coast, 0.0, 1.0)
    vx *= coast; vy *= coast
    if hypot(vx, vy) < SHIP_STALL_SPEED:           # stop cleanly instead
        vx = vy = 0.0                              # of creeping forever

# 3. Integrate.
x += vx
y += vy

# 4. Wrap (Mode B): center-based modulo, each axis independently.
x = x mod world_w                                  # result in [0, world_w)
y = y mod world_h
```

**Mass as a contributing factor** (a core feature of both modes):
mass divides thrust, so a heavier ship accelerates more slowly (the
"empty vs. full cargo hold" handling difference comes free when the
ship loader feeds real mass in), and mass scales the coast decay, so a
heavier ship glides longer after the thrust key is released. At
`SHIP_FRICTION_REFERENCE_MASS` the coast factor is exactly the profile's
`friction`.

**Feel note:** at the placeholder values, a ship coasting from max speed
(8.0 px/step) decays below the stall speed (0.05) in roughly 250 steps
(~4.2 seconds) - a gentle glide to a stop. If the
playtest feels wrong, tune the constants, not the equations.

### Defensive rules and explicit non-features

These are settled now so that no future implementer has to guess:

- **Zero/negative mass never divides.** `effective_mass` is floored at
  `MIN_SHIP_MASS`. The clamp is silent in v1: the physics loop runs 60
  times a second, and logging a warning per step is how you train
  everyone to ignore logs. The MVP profile is hard-coded nonzero; the
  *future ship loader* owns the load-time validation warning (spec 15
  precedent).
- **A ship with no thrusters cannot exist in v1.** Spec 15 legally
  allows an empty `thruster_ports` list, but the v1 profile is
  hard-coded with thrust, so the question cannot arise yet. The future
  ship loader decides whether a thrusterless blueprint is rejected at
  load time ("a playable ship needs at least one thruster port") or is
  allowed to drift forever; this doc does not pre-decide it.
- **No torque.** Thrust is applied at the ship's center, always. Port
  positions from spec 15 sidecars are count-based for stats and
  cosmetic at runtime (flame/muzzle placement). Moment of inertia and
  mass distribution are explicitly out of scope - without this sentence,
  someone will "helpfully" implement rotational dynamics and the spec
  triples in size.
- **No hitboxes, no collisions, no damage in v1.** A ship's world
  position is a point; the sprite is cosmetic. Hitbox shape (sprite
  dims, bounding circle, port cells - spec 15's rotating-corner
  precedent is relevant) lands with the game-objects doc (asteroids
  spec). Hitboxes must be world-space when they arrive: zoom and screen
  scale never touch collision geometry.
- **No randomness anywhere in v1.** `step_ship` is a pure function of
  its inputs. When asteroids arrive, the spawning code gets an
  injectable `random.Random` seam (the `starfield.generate(rng)`
  pattern) - reserving the habit now, retrofitting it later is worse.

### Entity seam (game objects, deferred)

v1 has exactly one entity: the player ship, represented by a
`ShipState` (x, y, vx, vy, angle) plus its `ShipFlightProfile`, stepped
by pure functions in `dtd/tactical/world.py`. Purity is load-bearing:
`step_ship` returns a **new** `ShipState` each step and never mutates
the one it is handed; `ShipState` is deliberately not frozen (the
screen holds and swaps the instance), unlike the profile. No entity
base class is introduced - that would be premature abstraction over one
implementor.

The seam is the module boundary: `world.py` imports no pygame and holds
no global state, so the future game-objects doc (asteroids, NPC ships,
projectiles) can add entity modules beside it - and Mode A's zone rules
can replace the wrap step - without reworking the flight model. This
doc specifies the ship's flight contract only; everything else about
"game objects" is a future doc's business.

## Mode B rules

- The world is the fixed design-space rect (World units above). The ship
  wraps on all edges, center-based: when the ship's center crosses an
  edge, it reappears at the corresponding coordinate on the opposite
  edge (per-axis modulo, which also recovers gracefully from any
  out-of-bounds position a future disturbance might produce).
- **Known limitation:** center-based wrap means the sprite is fully on
  one side, pops, and re-enters - the ship's center never shows it
  half-exited. An early proposal was to wrap on a bounding-circle margin so the
  ship fully leaves and re-enters; that refinement needs a hitbox
  radius, which v1 does not have. Candidate improvement for the
  game-objects doc, not v1.
- The camera is fixed at the world origin: the ship moves; the screen
  does not. There is no camera object in v1 (Mode A will need one).
- No minimap, no zoom, no parallax, no zone walls.
- The mode cannot be lost: there is no damage source (Scope). ESC
  returns to the Title Screen; window close (QUIT) ends the game.

## Controls and input

Keyboard only in v1 (gamepad deferred - see Scope). Held-key state is
tracked from KEYDOWN/KEYUP events by the screen (not polled from
`pygame.key`), because event injection is what makes it testable; the
screen decodes held keys into a `FlightIntent` (thrusting: bool,
turning: -1/0/+1) and the simulation never sees a pygame key code - we
use a decode-at-the-edges pattern.

- Up arrow (hold): thrust in the facing direction.
- Left arrow (hold): rotate counter-clockwise. Release: stop rotating.
- Right arrow (hold): rotate clockwise. Release: stop rotating.
- Left and right held simultaneously: turning intent 0 (neutral). The
  simulation never has to arbitrate.
- Thrust and turn are independent: holding both thrusts while rotating
  (the classic Asteroids feel).
- ESC: return to the Title Screen (`ScreenAction.SHOW_TITLE_SCREEN`, via
  the base class's `_esc_action` plumbing, spec 08: Code layout).
- F11 (app-level, spec 02) must keep working mid-mode: it toggles the
  display mode without moving the ship, changing the world, or
  re-randomizing the starfield. The starfield is design-space
  (spec 08), so it survives for free; the screen must compute its scale
  per draw rather than caching one.
- Space (fire) and C (collectors) from the old draft are NOT bound:
  there are no weapons or collectors to bind. They arrive with the
  game-objects doc.

## Rendering

All drawing happens inside `TacticalScreen.draw()`; the main loop's
"game rendering" step (6) stays empty, and the loop's black clear
remains the base fill. Draw order: starfield, then ship.

### Background

The existing spec 08 starfield generator, reused exactly as-is:
`generate(rng)` once at construction (rng injected - tests pass
`seeded_rng` for determinism), `advance(stars)` each frame for the
twinkle, `draw(stars, surface, scale)` as single physical pixels. No
amendment to spec 08 is needed for Mode B; Mode A's parallax will need
one, and that amendment is deferred to the Mode A doc.

### Player ship

- Sprite: the resource from `PLAYER_SHIP_IMAGE_ID`
  (spec 04 amendment), via `ResourceLoader.get_converted_image` (the
  display-format policy every blit consumer shares, spec 08
  implementation note). Resolution is attempted exactly once, on the
  first draw - the loader's store is fixed for the process lifetime
  (spec 03), so a later retry cannot find anything new - and the
  outcome (a surface, or nothing) is cached for the screen's lifetime.
  The sprite's native surface dimensions are its design-space size: it
  is scaled by the current scale and then rotated to the ship's
  heading - scale first, so the rotation resamples at the drawn size
  rather than scaling up a rotated native-size surface - and blitted
  centered on the ship's world position converted design-space to
  pixels. pygame's `transform.rotate` treats positive angles as
  counter-clockwise (spec 15's note), so a clockwise-positive heading
  `angle` is drawn with `-angle`. The rotation always starts from the
  freshly scaled original surface, never the previous frame's output
  (spec 15's rotation-mode lesson: no cumulative resampling smear).
- **Fallback placeholder (never invisible):** if nothing resolved on
  the first draw, log exactly one warning - that first draw only, never
  again for the screen's lifetime - and draw the fallback craft shape
  instead: an elongated triangle, 20px wide (base) by 30px tall (apex
  to base), apex facing the heading: fill `(200,200,200)`, white
  `(255,255,255)` outline 2px wide, drawn as a rotated polygon.
  Constants:
  `TACTICAL_FALLBACK_SHIP_WIDTH`, `TACTICAL_FALLBACK_SHIP_HEIGHT`,
  `TACTICAL_FALLBACK_SHIP_OUTLINE_WIDTH`,
  `TACTICAL_FALLBACK_SHIP_FILL_COLOR`,
  `TACTICAL_FALLBACK_SHIP_OUTLINE_COLOR`. This fallback is strictly
  temporary and will be removed once ship loading lands.
- The sprite id is NOT added to spec 03's required-resources list: a
  missing sprite degrades to the fallback, it does not stop the game
  (spec 03: unresolvable ids are not errors; an invisible player ship is
  a bad day).

### Audio

The tactical screen starts no music of its own in this doc - explicitly
deferred to a future doc (tactical music/SFX ids are not designed yet).
The main loop stops the Title Screen's music on entry, per the existing
precedent, so the transition is silent rather than overlapping.

## Screen integration and lifecycle

New package `src/dtd/tactical/`:

```text
src/dtd/tactical/
    __init__.py
    world.py      # ShipFlightProfile, ShipState, FlightIntent, step_ship,
                  # wrap_position, initial-state factory. Pure: no pygame,
                  # no I/O, no globals. Everything here is testable with
                  # zero pygame initialization.
    screen.py     # TacticalScreen(Screen): input decoding, starfield,
                  # sprite/fallback drawing, ESC wiring. Mode B rules.
```

- `TacticalScreen` (dtd/tactical/screen.py) follows the spec 08 screen
  contract: constructor accepts a `Theme` (built from the latest config
  by main, spec 13 pattern), the `ResourceLoader`, and an optional
  `rng: random.Random | None = None` for deterministic starfields (the
  TitleScreen pattern - production passes nothing); `_esc_action` is
  `SHOW_TITLE_SCREEN`; `update(events)` decodes held keys and performs
  exactly one flight step; `draw(surface)` renders as above. There are
  no widgets on this screen in v1, so no UIManager is needed yet - the
  HUD (minimap, scanner) arrives with later docs.
- `ScreenAction.SHOW_TACTICAL_MODE_B_SCREEN = 4` (spec 08 amendment).
- The dispatch table in `main.py` gains the matching factory entry
  (spec 08: Integration). A brand-new screen instance is constructed on
  every transition, exactly like every existing screen.
- **Lifecycle:** a fresh ship spawns at the world center, facing up, at
  rest, on every entry. There is no persistence and no "resume";
  leaving Mode B and re-entering always starts a new session.
- Naming: `TacticalScreen` and the `tactical/` package are mode-neutral
  on purpose. If "Mode A"/"Mode B" get real names, the enum
  member and class names are renamed by amendment then; v1 does not
  pre-commit to "Arcade" or any other label beyond the temporary button
  text.

## Constants table

All new `game_constants.py` entries (grouped under a "Tactical modes
(spec 18)" header, per house convention):

| Constant | Value | Purpose |
| --- | --- | --- |
| `TACTICAL_MODE_B_WORLD_W` | `DESIGN_W` (1920) | Mode B world width, design px. |
| `TACTICAL_MODE_B_WORLD_H` | `DESIGN_H` (1080) | Mode B world height, design px. |
| `MIN_SHIP_MASS` | 0.1 | Defensive mass floor for the thrust division. |
| `SHIP_FRICTION_REFERENCE_MASS` | 1.0 | Mass at which profile friction applies unmodified. |
| `SHIP_STALL_SPEED` | 0.05 | Below this coasting speed, velocity snaps to 0. |
| `PLAYER_SHIP_MASS` | 1.0 | Placeholder MVP profile: mass. |
| `PLAYER_SHIP_MAX_THRUST` | 0.3 | Placeholder MVP profile: thrust. |
| `PLAYER_SHIP_MAX_SPEED` | 8.0 | Placeholder MVP profile: max speed. |
| `PLAYER_SHIP_TURN_RATE_DEG_PER_STEP` | 5.0 | Placeholder MVP profile: turn rate. |
| `PLAYER_SHIP_FRICTION` | 0.98 | Placeholder MVP profile: coast friction. |
| `PLAYER_SHIP_IMAGE_ID` | `"ships/player/player.png"` | Placeholder ship sprite. |
| `TACTICAL_FALLBACK_SHIP_WIDTH` | 20 | Fallback triangle base, design px. |
| `TACTICAL_FALLBACK_SHIP_HEIGHT` | 30 | Fallback triangle apex-to-base, design px. |
| `TACTICAL_FALLBACK_SHIP_OUTLINE_WIDTH` | 2 | Fallback triangle outline, design px. |
| `TACTICAL_FALLBACK_SHIP_FILL_COLOR` | `(200, 200, 200)` | Fallback triangle fill. |
| `TACTICAL_FALLBACK_SHIP_OUTLINE_COLOR` | `(255, 255, 255)` | Fallback triangle outline. |
| `TACTICAL_MODE_B_LABEL` | `"title_screen.tactical_mode_b"` | Title Screen button language key (spec 08 amendment). |

## Testing

Test modules: `tests/test_tactical_world.py` (pure flight model - no
pygame fixtures needed), `tests/test_tactical_screen.py` (screen with
the autouse dummy-driver conftest), plus amendments to
`tests/test_title_screen.py`, `tests/test_screens_base.py`,
`tests/test_main.py`, and `tests/test_language_resources.py`. Existing
title-screen tests that pin "exactly two buttons" and the two-button
column geometry are updated, not deleted.

### Flight model (pure, pygame-free)

- `world.py` imports no pygame (a module-import pin, matching the
  spec 15 "remains pygame-free" precedent).
- Thrusting accelerates along the heading: at angle 0, vx grows; at
  angle -90 (up), vy grows negative; per-step delta equals
  `max_thrust / mass` exactly.
- Doubling ship mass halves the per-step acceleration; doubling thrust
  doubles it.
- A mass below `MIN_SHIP_MASS` (including spec 15's legal default of 0)
  clamps to the floor: no exception, no division by zero, and the
  acceleration equals `max_thrust / MIN_SHIP_MASS`.
- Speed never exceeds `max_speed` after any number of thrust steps, and
  the clamp preserves heading (the velocity direction is unchanged by
  clamping).
- Thrust frames apply no friction: from rest, on a fixed heading, the
  speed strictly grows each step until the clamp. (The qualifier
  matters: thrust against an existing velocity - the ship spun 180°
  while moving - decreases the speed, which is Newtonian deceleration,
  not friction.)
- Coast frames multiply velocity by the mass-scaled friction factor: at
  `SHIP_FRICTION_REFERENCE_MASS` the factor equals the profile's
  `friction` exactly; a heavier ship's factor is closer to 1 (longer
  glide over N coast steps than a lighter ship); a lighter ship's is
  smaller (shorter glide).
- An absurd friction/mass combination clamps the coast factor into
  [0.0, 1.0]: velocity never goes negative-sign-flipped or inverted.
- Stall snap: a coasting ship whose speed drops below `SHIP_STALL_SPEED`
  snaps to exactly (0.0, 0.0); from max speed at the placeholder values
  it comes to rest within a bounded number of steps (the ~250-step
  glide, asserted with a generous ceiling).
- Releasing thrust mid-flight preserves the current velocity and begins
  coasting on the next step.
- Rotation: right held advances the angle by `turn_rate` per step; left
  retreats it; no key leaves it unchanged; both keys held is neutral
  (0 intent, no rotation). The angle stays in [0, 360) across the wrap
  (an angle crossing 360 comes back at 0, mirroring Python modulo
  semantics - pin it, don't assume it).
- Rotation stops immediately on release: no residual rotation.
- Integration: every step moves the position by exactly the velocity.
- Purity: `step_ship` never mutates the `ShipState` it is handed - the
  input is unchanged after the call, and the returned state is a
  distinct object.
- Wrap: each axis wraps independently; a position exactly at the world
  edge wraps to 0; negative positions wrap into range; a position far
  outside the world (a simulated resize disturbance) is recovered into
  range by one step; after any sequence of steps the position is always
  in [0, world) per axis.
- The initial-state factory produces the world center, angle 270
  (= -90°, facing up, already inside the [0, 360) invariant), zero
  velocity.
- `ShipFlightProfile` is frozen: field assignment raises.
- Constants pin: the placeholder profile values reproduce the target
  numbers (0.3 / 8.0 / 5.0 / 0.98 / 0.05), and
  `PLAYER_SHIP_IMAGE_ID` is composed from `SHIP_RESOURCE_ID_PREFIX`.

### TacticalScreen (pygame, dummy drivers)

- The constructor builds a fresh initial ship state and a starfield from
  the injected rng; two screens built with the same seed have identical
  starfields (`seeded_rng` pattern).
- ESC via `handle()` returns `SHOW_TITLE_SCREEN`; unrelated keys return
  None.
- KEYDOWN up starts thrusting; KEYUP up resumes coasting (probed
  through the ship state after `update()`).
- Left/right held keys produce turning intents -1/+1; both held produce
  0.
- `update()` performs exactly one flight step per call (state advances
  by exactly one step's worth per update - assert on a known angle/
  velocity delta).
- Draw order: starfield pixels first, ship pixels over them (pixel
  probes or a draw-order spy); stars are single physical pixels at the
  current scale.
- The ship is drawn centered on its world position converted by the
  current scale, rotated to its heading: a ship at angle 0 and the same
  ship at angle 90 produce different pixel patterns at the same
  position.
- Sprite resolution, happy path: with a fake loader resolving
  `ships/player/player.png`, the resolved surface is drawn in place of
  the fallback (no fallback-triangle pixels, no warning logged),
  rotated to the heading.
- With nothing resolving: the fallback triangle is drawn (pixel probe
  at the expected rotated position/color) and exactly one warning is
  logged across two consecutive draws - the ship is never invisible,
  and the warning is not per-frame spam.
- Drawing at two surface sizes (simulated resolution change) does not
  change world state, does not regenerate the starfield, and scales the
  ship/stars by the surface's scale (the F11 invariant).
- The constructor requests no music playback (spy on the audio
  manager): the deferral is real, not accidental silence.

### Amendments and integration

- The Title Screen constructs exactly three Buttons, in order:
  Tactical Mode B, Options, Exit Game (updates the existing
  two-button/count tests); the column re-centers for three options
  (existing geometry test updated).
- The new button's label resolves from `title_screen.tactical_mode_b`
  under en-us and de. Note: `tests/test_language_resources.py` pins
  the shipped en-us resource only today, so this amendment adds the de
  coverage (a new test or parametrization over both shipped files),
  and `TACTICAL_MODE_B_LABEL` must join that file's
  `UI_TEXT_CONSTANT_NAMES` tuple in the same change that adds the key
  (the file's own stated convention).
- Clicking the new button makes `handle()` return
  `SHOW_TACTICAL_MODE_B_SCREEN`; clicking elsewhere returns no action.
- `ScreenAction` has `SHOW_TACTICAL_MODE_B_SCREEN = 4` (base-class
  enum test).
- The dispatch table maps the new action; `_create_screen` builds a
  `TacticalScreen` with a Theme from the latest config and the shared
  loader (main-loop tests).
- Title-to-tactical transition stops the Title Screen's music (the
  existing loop precedent, pinned for the new pair).
- Tactical-to-title (ESC) constructs a fresh TitleScreen whose music
  restarts (round trip through the real loop, if the existing main-loop
  test harness allows; otherwise pinned at the screen level).

## Acceptance criteria

- Launching the game shows three Title Screen buttons; clicking
  "Tactical Mode B" enters the Mode B screen with the ship centered,
  facing up, at rest.
- Holding Up accelerates the ship in its facing direction; releasing
  thrust coasts the ship to a gentle stop (seconds, not instant).
- Holding Left/Right rotates the ship; releasing stops rotation
  immediately.
- The ship wraps around all four world edges and can cross the seam
  repeatedly without leaving the world or losing velocity.
- ESC returns to the Title Screen; re-entering Mode B spawns a fresh
  ship.
- F11 toggles fullscreen mid-flight without disturbing the ship's
  position, velocity, heading, or the starfield.
- With no ship sprite installed, the game still plays: a gray fallback
  triangle stands in, and exactly one warning is logged. Dropping a
  sprite at `resources/ships/player/player.png` makes it render,
  rotated, in its place - on the next launch, since the resource
  loader scans exactly once at startup (spec 03).
- The full test suite passes hermetically (dummy SDL drivers, no real
  persistence, no display required).

## Open questions (all resolved)

1. **Control scheme?** Keyboard only in v1: arrows for thrust/rotate,
   ESC for exit. Gamepad is deferred until the codebase has gamepad
   plumbing at all. Space/C stay unbound until weapons/collectors exist.
2. **Physics model: Newtonian or arcade?** A hybrid model:
   Newtonian acceleration and inertia, damped by multiplicative friction
   to a gentle stop, with a stall snap. Mass scales both the thrust
   division and the coast decay (Equations above).
3. **Are world coordinates design pixels?** Yes (World units). Mode B's
   world is the fixed 1920x1080 design rect, resolution-independent.
4. **Where does the zone size come from?** N/A for Mode B (fixed design
   rect). Mode A's zone size is a mission/story parameter, decided in
   the Mode A doc.
5. **Does a spec 15 blueprint drive the in-game ship?** Not in v1: the
   profile is hard-coded. The future ship-loader doc derives profiles
   from sidecars; spec 15's format already preserves unknown keys and
   carries `mass`/`level`, so it needs no rework.
6. **What happens beyond the world edge / when the ship is destroyed?**
   Neither exists in v1: edges wrap (Mode B), and there is no damage
   source. Both questions return with the Mode A and game-objects docs.
7. **Separate docs for the two modes?** This doc is the shared contract
   + Mode B. Mode A (with the minimap, parallax, and the spec 08
   starfield amendment) gets its own doc(s) after this lands - writing
   Mode A's detail before the core's API exists guarantees rework.
8. **Minimap: Widget or bespoke drawing?** Deferred with the minimap to
   the Mode A doc; the Widget taxonomy (spec 04) is the leading
   candidate, but that doc decides.
9. **Determinism seam?** Nothing random exists in v1's simulation; the
   starfield already takes an injected `random.Random`, and future
   entity spawning must follow the same pattern (Entity seam above).

## Dev plan

1. **(stage 1 - mandatory first stage): implement
   the amendments to previous spec docs.** Update spec 08 in place
   (three menu options; the new button; `ScreenAction` member; dispatch
   entry described) and spec 04 in place (the `PLAYER_SHIP_IMAGE_ID`
   table row), per the Amendments section above. Code: add
   `ScreenAction.SHOW_TACTICAL_MODE_B_SCREEN = 4`; add
   `TACTICAL_MODE_B_LABEL` and the language keys (`title_screen.
   tactical_mode_b` in en-us and de); add the third Title Screen button
   above Options with its click callback. The dispatch-table entry is
   intentionally NOT added in this stage - the factory cannot construct
   a `TacticalScreen` that does not exist yet (stage 3); until then the
   button click rides the loop's existing unhandled-action log path.
   Cover the Amendment bullets under Testing (title-screen count/order/
   label/click, enum, language-resource pins); update the existing
   two-button tests. Ensure all new tests pass and that no existing
   tests fail.
2. **The flight model.** Create the `dtd/tactical/` package with
   `world.py`: `ShipFlightProfile`, `ShipState`, `FlightIntent`,
   `step_ship`, `wrap_position`, and the initial-state factory, plus all
   constants-table entries in `game_constants.py`. Pure module: no
   pygame import, no I/O, no globals. Write the full Flight-model test
   list (pygame-free). Ensure all new tests pass and that no existing
   tests fail.
3. **TacticalScreen and wiring.** Implement `dtd/tactical/screen.py`:
   held-key tracking decoded into `FlightIntent`, one step per
   `update()`, starfield lifecycle (injected rng), sprite resolution
   with the fallback triangle, ESC wiring, per-draw scale. Add the
   dispatch-table factory entry and `_make_tactical_screen` in
   `main.py`. Write the TacticalScreen and integration test lists.
   Ensure all new tests pass and that no existing tests fail. Manual
   smoke check: `python main.py`, enter Mode B from the Title Screen,
   fly, wrap, ESC back out, F11 mid-flight.
4. **Verification pass.** Do all tests pass? Are all acceptance
   criteria met? Flip this document to "active" status and remove the
   "Amendments to previous spec docs" section (per docs/README.md: the
   section is removed from the amending document once its amendments
   are carried out).
   
