---
description: Describes the game's two tactical modes for ship combat/asteroid mining.
status: proposed
---

# Tactical modes

The game will have two distinct tactical modes. Both modes offer a top-down view of
the player's ship on a 2D plane. The player can steer and thrust in any direction
on that 2D plane. Other game objects, such as asteroids or non-player ships, exist
on the same 2D plane.

There is no toggling between modes - the two modes are completely separate, but they
share a common code base that can drive either mode.

## Tactical mode "A"

- takes place within a large rectangular bounded area called the "zone" (the zone can be larger than the screen size).
- the size of the zone is set before the tactical mode begins and cannot be altered while tactical mode is running.
- a minimap shows the player's current location within the zone, with a highlighted rectangle showing the currently-visible extent.
- parallax background scrolling as you fly around the zone.
- player's ship stays centered in screen at all times.
- hard wall at zone edge. "this is the edge of your mining claim. you can't proceed any further".
- player can mouse wheel to zoom in or out, with a minimum/maximum zoom factor applied.

## Tactical mode "B"

- the zone dimensions always exactly match the screen dimensions (a fixed design-space rect, resolution-independent)
- screen wrap on all edges - the player's ship moves; the camera doesn't.
- static starfield background (using existing starfield generator introduced in the 08 spec).
- no minimap needed (you can't actually go anywhere).
- no zoom in/out.

## Configuration

The following configuration properties are introduced by this spec doc:

```json
{
  "minimap": {
    "opacity": 0.5
  }
}
```

- `minimap.opacity`: any fractional number between 0.1 and 1.0. Valid fractional numbers
  are clamped to this range. Invalid values (not a number) raise `InvalidConfigError` as per the 01 spec.

## Game objects

There is always at least one game object: the player's ship. This applies to both modes.

Other game objects (consider moving these to future spec docs...):
- TODO asteroids
- TODO NPC ships
- TODO mineral clouds
- TODO projectiles (friendly and hostile)

## Controls and input

Keyboard and gamepad (xbox-style) input are both supported:

Keyboard:
- up arrow: thrust
- space: fire primary weapon (press versus hold depending on weapon; weapon types to be defined later)
- c: hold to activate collectors (mineral collectors to be defined later)
- left: hold to rotate the craft counter-clockwise, release to stop rotation
- right: hold to rotate the craft clockwise, release to stop rotation

## Units and scaling

All sprite images are considered to be in design resolution (as described in the 04 spec).
All world units are also in design resolution, independent of screen resolution.
Both tactical modes use this resolution as the baseline for scaling calculations.
For example, at zoom level 1, a game object that is 128x128 should scale to 85x85
if the game is in 1280x720 resolution, or scale to 171x171 when the game is at 2560x1440.

But in addition to changing the game's display resolution, the player has the option (in mode A)
of applying a zoom factor to the tactical mode. The zoom increment is an integer step count,
never an accumulated float: the effective display scale is always the fit scale multiplied by 1.25^steps."

Every zoom increment changes the current zoom
factor by +/- 0.1x.

## Background

Both modes offer a starfield background.

In mode B, the background uses the existing starfield generator, which creates unmoving
single-pixel grayscale stars that do not move, but whose intensity slowly oscillates between
light and dark.

In mode A, the background stars must have an additional z-order which controls their movement
as the player flies around the zone. Stars with a higher z-order scroll more slowly, to give
the illusion of motion, even as the player's ship stays fixed at the center of the screen:

- z-order 1: stars scroll at a rate equal to the player ship's speed, but in the opposite direction.
- z-order 2: stars scroll at a rate equal to 2/3 of the player ship's speed.
- z-order 3: stars scroll at a rate equal to 1/3 of the player ship's speed.
- z-order 4: stars do not scroll.

## Minimap

Mode A offers a minimap, which is a rectangular display in the upper-right corner of the screen
(no margin). The aspect ratio of the minimap matches that of the zone itself, but the largest
dimension of it can be no larger than 300px. For example, if the zone is 10000x5000, the minimap
would be displayed as 302x152 (including border).

The minimap has a white 1px border on all sides.

The minimap is drawn with 50% opacity by default, but respects the `minimap.opacity` property
from game configuration.

The visible area of the zone is represented by a light gray screen-shaped (i.e. 16x9) rectangle
overlaid on the minimap at the corresponding location. For example, if the player is currently
in the very top-left corner of the zone, the overlay should appear in the top-left of the
minimap, scaled according to the zone size.

The minimap does not appear in mode B.

## Open questions

1. Should the minimap display all game objects outside of the visible zone? Or should
  a "fog of war" effect be applied, such that game objects that are currently off-screen
  do not appear on the minimap?
2. Should modes A and B be covered by separate spec docs?

## Testing

## Acceptance criteria

## Dev plan



Major problems

 1. Three mandatory sections are empty (lines 110–114).
 Testing is mandatory per docs/README.md ("Each spec doc must have a Testing section"). Acceptance criteria is optional
 only because it can be inferred from Testing — and there's nothing there to infer from. This alone blocks
 implementation.

 2. The hard part is entirely unspecified: the simulation.
 This doc is titled "Tactical modes", but the tactical mode — the thing that actually runs — has no specification.
 Missing, at minimum:

 - Input model. "The player can steer and thrust in any direction" (line 9) is not implementable. Keys? Mouse aiming?
   Is thrust a held key, is steering rotational or directional, does the ship face its velocity or its heading? Wheel
   events are already claimed by Sliders (spec 12) — in-mode wheel handling needs to say who owns it.
 - Physics model. Inertia/Newtonian drift, or arcade drag-to-stop? Acceleration, max speed, turn rate? Units and how
   they map to design pixels per SIM_STEP.
 - Coordinate space. "World units" are never defined. Given line 58, I assume world coordinates are design pixels
   (hence a "10000x5000" zone, line 88) — but that must be stated, because every downstream calculation (camera,
   minimap, wrap, collision) hangs off it.
 - Tick model. The project's convention (AGENTS.md) is SIM_STEP = 1/60 in game_constants.py, accumulator owned by the
   test harness, clock.tick(60) in game code. The spec must say: one sim step per rendered frame, and what happens when
   a frame overruns the 16.7 ms budget (the sim slows down — a real, accepted limitation worth documenting, plus a
   sentence on why wall-clock-based stepping is banned: hermetic tests).
 - Entity contract. "Game objects" (51–54) is one paragraph about what will be a multi-thousand-line subsystem. Define
   only the interface here (position, velocity, sprite, update(step), lifetime), and explicitly cut
   asteroids/NPCs/weapons/collection to a later doc.
 - Death/exit. "If the player's ship is destroyed, the tactical mode ends" (53–54) — how does it end? Which
   ScreenAction? Where does the player go? And "destroyed" is a term no existing spec defines: spec 15 gives ships
   mass, ports, and level — there is no hull/HP/damage concept anywhere in the spec set. Either define it or defer it.
 - Mode B world bounds (27–34). "Screen wrap on all edges" — wrap around what? If the world is literally one screen,
   then changing resolution changes the playfield size, which is a gameplay (and test) difference. Recommend: mode B's
   world is a fixed design-space rect (1920x1080) so it's resolution-independent.

 3. There is no way to enter or exit either mode, and "Story Mode"/"Arcade Mode" don't exist.
 Lines 17 and 29 lean on two named game modes that appear in zero other spec docs (grep: arcade and story mode only
 match this file). The Title Screen currently offers exactly two buttons — Options and Exit Game (spec 08:98–104,
 acceptance at 243–249). ScreenAction has QUIT / SHOW_TITLE_SCREEN / SHOW_OPTIONS_SCREEN only
 (src/dtd/screens/base.py:25-36). And the main loop's render step literally says "game rendering - none yet, it arrives
 with a future spec" (src/dtd/main.py:205).

 So this spec is the future spec, and it must either:
 - add an "Amendments to previous spec docs" section (Title Screen mode buttons + new ScreenAction members + main-loop
   dispatch table + main-loop render step), which mandates a Dev plan whose stage 1 is the amendments; or
 - state explicitly that mode entry/exit is out of scope, with a named follow-up doc.

 Right now it's silently assumed, which is the kind of gap that eats a whole implementation stage.

 4. The zoom model contradicts the project's own established precedent.
 Line 64–65: "Every zoom increment changes the current zoom factor by +/- 0.1x." That's an accumulated float. Spec 15
 explicitly rejects this exact pattern (docs/15-ship-editor.md:256-259):

 │ "The zoom state is an integer step count applied on top of the fit view, never an accumulated float: the effective
 │ display scale is always the fit scale multiplied by 1.25^steps. This keeps the pixel-mapping arithmetic
 │ deterministic at every zoom level."

 0.1 is not representable in binary; eleven increments up and eleven down will not return you to 1.0, and every
 zoom-dependent clamp and pixel assertion in the test suite becomes flaky. Use spec 15's shape: integer step count + a
 per-step factor (multiplicative 1.25^n, or additive steps deriving factor = clamp(base + 0.1 * steps) computed fresh
 each time — never factor += 0.1). Also unquantified: min/max zoom, default zoom, whether a wheel notch at the clamp is
 a no-op (spec 15 pins that), keyboard keys and their repeat rate, and whether zoom is per-mode or persisted (it's not
 in Configuration, which is probably right — say so).

 5. The parallax background is under-specified in ways that will produce a buggy implementation.
 Lines 75–82:

 - "scroll at a rate equal to the player ship's speed" is a rate formulation. Rate-based per-frame accumulation drifts,
   is frame-order dependent, and is hostile to deterministic testing. Formulate it by position: screen_offset =
   camera_position * parallax_factor with factors 1, 2/3, 1/3, 0. Same observable behavior, exact arithmetic, trivially
   assertable.
 - "z-order" collides with draw order. Higher z = farther away here (z4 doesn't scroll), but painter's-algorithm code
   that sorts ascending by "z-order" will draw the skybox last and paint over everything. Rename to "depth layer" and
   state the draw order explicitly (layer 4 first, layer 1 last).
 - Where do the stars live? A "very large" zone with 150–300 stars (STARFIELD_MIN_STARS/MAX_STARS) is one star per
   160,000 px² at 10000x5000 — an empty sky. Do the layers tile? Wrap? Are stars world-anchored in the zone or
   screen-space tiling? What happens at zone edges?
 - Do mode A stars twinkle (spec 08 oscillation) or not? Unspecified.
 - Interaction with zoom is unspecified. Does a zoomed-out view spread the parallax layers, or keep star screen
   positions fixed?
 - "using existing starfield generator" (31, 71) is not accurate as written. The existing module
   (src/dtd/screens/starfield.py) generates stars in design space 0..DESIGN_W-1, has no layer field, and lives under
   dtd/screens/. Mode A needs either an amendment to spec 08 (generalize Star with a layer + a tiled/world-space mode)
   or a new module with its own spec text. Pick one and document it — that's an amendment, which again makes the Dev
   plan mandatory.

 6. The minimap's viewport overlay ignores zoom, and has no formula.
 Lines 96–99: "a light gray screen-shaped (i.e. 16x9) rectangle overlaid on the minimap... scaled according to the zone
 size." Scaled according to zone size alone is wrong — the visible area also scales with zoom and with the design
 viewport. Give the arithmetic: overlay_w = (DESIGN_W / zoom) * (minimap_interior_w / zone_w), etc. Also: what happens
 when the viewport is larger than the zone (small zone, zoomed out) — clamp the overlay to the minimap interior?

 Minor concerns

 - Config clamping is right, but the why is missing (48–49). Clamping instead of erroring is a good call, and here's
   the reason worth writing down: per spec 01, a nested validation failure becomes InvalidConfigError, and
   load_game_config traps ConfigError and returns whole-config defaults (src/dtd/game_config.py:135-144). So an
   out-of-range minimap.opacity with a plain ge/le pydantic validator would silently reset the player's fullscreen
   mode, resolution, display index, audio settings, language, theme and font. Document that rationale, then pin it in
   tests.
 - Pin the type-acceptance edge cases. minimap.opacity: 1 (int), "0.5" (string), true (bool — Python's bool is an int
   subclass and pydantic's lax-mode coercion behavior here should be pinned by test, not assumed), null, {}. State
   which raise and which clamp. Note: pydantic isn't installed in this environment (no .venv in the project), so I
   could not empirically verify the coercion table — write the test, don't trust my prose.
 - Unit of "px" is unstated throughout the Minimap section. Design pixels per spec 04, presumably — then the 300px cap
   must be design px, and spec 04's "border widths get a floor of 1" rule applies (a 1px design border at 1280x720
   would otherwise round to 0). Say it.
 - Internal arithmetic contradiction (87–89). "the largest dimension of it can be no larger than 300px" then "the
   minimap would be displayed as 302x152 (including border)". 302 > 300. Clarify that the cap applies to the interior
   drawing surface (10000x5000 → 300x150 interior + 1px border = 302x152).
 - Degenerate aspect ratios. A 100000x500 zone yields a 300x15 interior; a 500x10000 zone yields 15x300. Specify a
   minimum interior size (or a documented degenerate behavior) so the widget can't collapse to a line.
 - Hard-coded colors fight the theming system (91, 96). Spec 04 puts colors in Theme. Either add theme color names or
   state explicitly that the minimap is deliberately not themeable (and why — it's a map, not chrome).
 - Line 23's quoted string is a UI string. Per spec 16 it must come from a LanguageManager key (e.g.
   tactical.zone_edge_blocked). And the behavior is undefined: shown on every wall contact? Once per mode? Debounced?
   Rendered with a Label, a TextPanel, or a HUD toast? Duration?
 - No constants table. The project convention is a named-constants table (game_constants.py: STARFIELD_*, DESIGN_W,
   UI_*). This mode needs: max speed, acceleration, turn rate, zoom min/max/step/default, default zone size, minimap
   max dimension, minimap border width, parallax factors, edge-message repeat delay. Add the table — it turns
   "judgement call during implementation" into "assertable constant".
 - No resource IDs. Per spec 04: "This table is the canonical list of UI resource ids... New core UI resources are
   added here first via an 'Amendments' section". You need ship/asteroid/zone-edge graphics IDs, plus a defined
   fallback if the player's ship sprite doesn't resolve (spec 04: unresolvable IDs are not an error — an invisible
   player ship is a bad day). Also decide whether any of them join REQUIRED_RESOURCE_IDS
   (src/dtd/game_constants.py:290).
 - No audio. Title and Options screens both carry music IDs (spec 04 table). State whether the tactical modes play
   music/SFX — or explicitly defer.
 - F11 mid-mode (spec 02). Must work, and must not move the player's world position or re-randomize the starfield (spec
   08: stars are design-space precisely so regeneration on resolution change is unnecessary — carry that invariant
   forward).
 - Determinism seams. Any random element needs an injectable random.Random like starfield.generate(rng) (spec 08's
   pattern, seeded_rng fixture).
 - Duplication: line 31 and lines 69–73 describe the same mode B background twice. Consolidate into ## Background.
 - Naming placeholders. "Tactical mode A" / "mode B" will become package, module and class names. Lock the real names
   before stage 1 ("Story Mode" vs "Arcade Mode" vs something better — and note "Arcade Mode" currently means nothing
   in the spec set, so it needs a definition or a deferral).
 - Frontmatter description says "ship combat/asteroid mining" — this doc promises combat it does not specify. Keep the
   description aligned to the actual scope, or the scan-the-spec-set trick stops working.

 Open questions (line 103–108) — suggested answers

 1. Minimap: all objects vs fog of war?
 Suggested: neither, in v1 — draw the player marker and the viewport overlay only. Justification: the object list comes
 from a simulation this doc doesn't define; a fog-of-war rule needs a detection concept, which needs sensors/scan
 stats, which is another spec. Record it as: "v1 draws player + viewport; object blips are deferred to the future
 game-objects spec, which will define detection." That keeps the minimap fully testable with zero dependencies. Also
 fix the wording: "objects outside of the visible zone" should read "outside the visible area/viewport" — the zone is
 the whole play area.

 2. Should modes A and B be covered by separate spec docs?
 Yes — and I'd split three ways, not two. My recommendation:

 ┌───────────────────────────────┬────────────────────────────────────────────────────────────────────────────────────┐
 │ Doc                           │ Scope                                                                              │
 ├───────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────┤
 │ 18-tactical-modes.md (keep,   │ Shared tactical contract + mode A only: world units, tick model, entity interface, │
 │ rewrite)                      │ input, physics, camera, zone + hard edge, zoom, parallax background, mode          │
 │                               │ entry/exit amendments                                                              │
 ├───────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────┤
 │ 19-ui-widget-minimap.md       │ The minimap as a Widget subclass — matches the existing                            │
 │                               │ 06/07/09/10/11/12/14-ui-widget-* series, owns the minimap config section,          │
 │                               │ themeable-ness, geometry math. Independently testable without a running sim.       │
 ├───────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────┤
 │ 20-arcade-tactical-mode.md    │ Mode B: wrap, static starfield, fixed camera. Small, optional, easter-egg-grade.   │
 │ (later)                       │                                                                                    │
 ├───────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────┤
 │ future                        │ game objects (asteroids, NPC ships, weapons, collection), zone/mission generation, │
 │                               │ strategic↔tactical wiring                                                          │
 └───────────────────────────────┴────────────────────────────────────────────────────────────────────────────────────┘

 Reasoning beyond size: mode B is the acceptance test of the abstraction. If your core (spec 18) is right, mode B is a
 ~30-line config-of-differences doc written after the core exists. Specifying it in detail before the core's API exists
 guarantees rework. Similarly, the minimap is pure presentation with its own config key — it's a widget by this
 project's own taxonomy, and pulling it out keeps 18 focused on the sim.

 Questions I'd add to your Open questions list (they're the ones blocking a tight spec):
 1. Control scheme (keys, mouse, gamepad ever)?
 2. Physics model: Newtonian inertia or arcade drag? Max speed?
 3. Are world coordinates design pixels?
 4. Where does zone size come from (a mission/story parameter, or config)? Is it configurable at all?
 5. Does the ship blueprint from spec 15 (sidecar json: ports, mass, level) drive the in-game ship's sprite and stats?
    Where do player-owned ship files live at runtime?
 6. What does the player see beyond the zone edge (black void? boundary line?) and is the wall center-based or
    bounding-box based?
 7. What actually happens when the ship is destroyed — cost, restart, return to strategic view?

 Spelling and grammar

 - 71–73: "unmoving single-pixel grayscale stars that do not move" — tautology. Pick one.
 - 23: "this is the edge of your mining claim. you can't proceed any further" — sentence-case it, and mark it as a
   language key rather than prose.
 - 87–89: contradiction, see above.
 - 105: "outside of the visible zone" → "outside the visible area".
 - 24: "player should be able to zoom in/out (mouse wheel and/or keyboard shortcuts) the view" — mangled; "the player
   may zoom the view in and out with the mouse wheel or the [keys] shortcuts."
 - 48: "any fractional number between 0.1 and 1.0" — say inclusive: "0.1 to 1.0 inclusive".
 - 75: "an additional z-order" → "an additional depth layer".
 - Style nit: the doc mixes bullets-per-mode with prose in later sections; other docs in this set (08, 12, 15) use
   named subsections + constants tables. Consistency will help the next reader.

 Clarifications for you

 1. Is spec 18 intended to be the "game rendering arrives with a future spec" moment in main.py? If yes, it owns the
    loop wiring.
 2. Do you want the minimap implemented as a Widget (inherits Theme, UIManager, Scale), or as bespoke tactical-HUD
    drawing? My vote: Widget, and it strengthens the split argument.
 3. Is Arcade Mode a real planned feature or genuinely an easter egg? "Easter egg" implies a hidden entry mechanism,
    which is a spec-worthy behavior in itself.
 4. Is there a save/load concept yet for the player's owned ship? That determines whether the tactical mode consumes a
    spec-15 blueprint or takes a ship as a constructor argument.

 One concrete design suggestion (regardless of split)

 Draw a hard seam between simulation and presentation, and make the presentation a thin Screen subclass:

 ```
   src/dtd/tactical/
       world.py      # entities, physics, zone, wrap — pure, pygame-light (Rect/Vector2 only)
       camera.py     # world→design transform, zoom, centering, parallax offsets
       mode_a.py     # zone rules            mode_b.py  # wrap rules
       screen.py     # TacticalScreen(Screen): input → world, world → draw calls
 ```

 Everything in tactical/world.py and tactical/camera.py should be testable with zero pygame initialization — no
 pygame_ready fixture, no surfaces. That's what keeps a spec this large testable: the physics, wrap, clamp, zoom and
 parallax math all become plain assertion tests, and the rendering tests stay few and boring.

 Final verdict

 Needs major rework — which is exactly what a self-declared rough draft should get, so no insult intended, sir. The
 bones are good: the two-mode contrast is crisp, the design-resolution inheritance is correct, and you already sensed
 the size problem.

 Concretely, to make this implementable:
 1. Fill in Testing (it's mandatory) and Acceptance criteria.
 2. Specify the simulation: input map, physics model, world units, tick model, entity interface, exit path.
 3. Replace the additive ±0.1x zoom with spec 15's integer-step model, and add the numbers (min/max/default).
 4. Rewrite the parallax section in terms of depth layers + camera position, and name the amendment to spec 08's
    starfield.
 5. Add a constants table and resource-ID table (and the corresponding spec 04 amendment section).
 6. Split: 18 = core + mode A, 19 = minimap widget, 20 = arcade mode B. Once 18 is written properly it will blow well
    past 250 lines, so a Dev plan stops being optional — and if you add an Amendments to previous spec docs section for
    the Title Screen/ScreenAction/main-loop wiring, stage 1 must be those amendments.

 Say the word and I'll draft the split skeleton (18/19/20 outlines with the constants and test tables) — but per the
 review protocol I haven't touched the doc, sir.
 
 
 
 
 
 Good question, sir, and the instinct that something is out of order is correct — but the fix isn't "write the ship doc
 first." It's to notice that you're conflating two different things:

 - The physics contract: what quantities the simulation consumes, their units, and the equations that combine them.
 - The stat derivation: how a blueprint (sprite + sidecar json + upgrades + crew) produces those quantities.

 The simulation needs the first. It does not need the second. Specify the shape now; defer the provenance. That's
 dependency inversion, and it dissolves the ordering problem.

 The codebase is already built for this split

 Spec 15 anticipated you, sir. Three forward-compatible hooks are sitting right there in docs/15-ship-editor.md:

 - Unknown keys are preserved by design (line 465: "NOT changing/removing any unrecognized keys"; line 496-497: "extra
   keys in a port list entry (ignore them)", "extra top-level keys (ignore them)"). A future stats spec can add
   "armor": 40, "thruster_power": 12, "class": "viper" to the sidecar and the editor will shrug and keep them.
 - level was explicitly declared out of scope (open question 1, resolved: "level-handling is explicitly out-of-scope
   for this tool. Hand-editing is fine."). The stat semantics were deliberately left as a hole for a later doc to fill.
 - The raw material already exists: top-level mass, plus gun_ports / thruster_ports / collection_ports counts with
   per-port level.

 And the rotation-mode section (lines 315-360) already establishes the runtime precedent you'll need: pygame rotates
 about the surface center, and port markers "follow their assigned cells as the sprite image rotates." So
 sprite-center-as-pivot and rotating port offsets are settled facts, not new decisions.

 What spec 18 should contain (about half a page)

 A frozen value object that the sim consumes, and only the flight-relevant subset:

 ```python
   @dataclass(frozen=True)
   class ShipFlightProfile:
       """The sim's complete view of a ship's flight characteristics.

       Deliberately independent of how these numbers are derived: the ship
       loader (future spec) computes them from a blueprint; the simulation
       only ever sees this. Units are world px per SIM_STEP (spec 18).
       """
       mass: float
       max_thrust: float     # already resolved: thruster_count * power_per_thruster
       max_speed: float
       turn_rate: float      # degrees per SIM_STEP, per spec 15's ROTATION_ADVANCE_PER_FRAME precedent
       drag: float           # 0.0 = Newtonian drift, 1.0 = dead arcade stop
 ```

 Plus the equations, with placeholder constants clearly labelled as such:

 ```python
   MIN_SHIP_MASS = 1.0            # placeholder; see spec 18: degenerate blueprints
   SHIP_ACCEL_SCALE = 1.0         # placeholder - tuning lands with the ship stats spec
   SHIP_MAX_SPEED_SCALE = 1.0     # placeholder
 ```

 ```
   accel_per_step = (max_thrust / max(mass, MIN_SHIP_MASS)) * SHIP_ACCEL_SCALE
   velocity = clamp_magnitude(velocity + heading * accel_per_step, max_speed)
   velocity *= (1.0 - drag)
   position += velocity
 ```

 Now your sentence — "holding up applies 0.3 px/frame² up to 8 px/frame max" — becomes fully writable: the form is
 pinned, the two numbers are named placeholder constants. And your tests stop asserting gameplay feel and start
 asserting structure, which is what a hermetic suite should do anyway:

 ```python
   def test_double_ship_mass_should_halve_acceleration_per_step() -> None: ...
   def test_more_thrusters_should_raise_max_thrust_proportionally() -> None: ...
   def test_step_with_zero_mass_should_clamp_to_MIN_SHIP_MASS_and_log_warning() -> None: ...
   def test_velocity_should_never_exceed_max_speed_after_many_thrust_steps() -> None: ...
   def test_drag_of_zero_should_preserve_velocity_indefinitely_when_not_thrusting() -> None: ...
 ```

 Those tests are stable across every future retuning of the numbers. Write the ship-stats spec later and only the
 derivation module changes.

 Landmines you must decide now, in 18 (they're sim behavior, not stat design)

 These can't be deferred, and two of them are live contradictions with spec 15:

 1. mass: 0 is a spec-15-blessed default. docs/15-ship-editor.md:456 — "all other fields (top-level mass, port-level
    level) default to 0"; line 483: missing mass is merely a warning, "Warning: ship has no mass!". So a legal,
    editor-produced blueprint has zero mass → max_thrust / mass is a division by zero on day one. Define the floor
    (MIN_SHIP_MASS) plus a logged warning, and test it.
 2. An empty thruster_ports list is legal per spec 15 ("Unusual but acceptable Json... an empty port list"). A ship
    with no thrusters cannot accelerate: define whether that's rejected at load time ("a playable ship needs at least
    one thruster port") or whether the sim just drifts.
 3. Torque: yes or no? Port positions exist in image space, so thrust could apply force off-center and create rotation.
    Decide and write it down: "v1: no torque. Port cells are count-based for stats and cosmetic at runtime (thruster
    flame placement, weapon muzzle location). Moment of inertia and mass distribution are explicitly out of scope."
    Without that sentence, someone (me, probably) will "helpfully" implement rotational dynamics and the spec triples
    in size.
 4. Heading vs velocity: does the ship face where it points (asteroids-style drift) or where it moves (car-style)?
    Independent of stats, purely a controls decision — but it decides whether "steering" and "thrust" are separate
    inputs.
 5. Hitbox: a ship is an arbitrary bitmap. Circle of radius derived from sprite dims? Bounding box? Port-cell based?
    Spec 15's "Sprite corners" section (line 363-365) already accepts bounding-box growth during rotation, so there's
    precedent. And hitboxes must be world-space: zoom scales the picture, never the collision.
 6. Units. I'd avoid "px per frame" in prose: "frame" is a rendering concept, and per AGENTS.md the fixed-step
    accumulator belongs to the test harness. Write per SIM_STEP (the 1/60 constant in game_constants.py) — same
    numbers, honest name.

 Direct answers to your three options

 - "Write a spec doc to fully specify ship characteristics first?" No — a full ship spec right now would be pure
   speculation, since armor/weaponry have no consumer until game objects exist. You'd write it twice.
 - "Continue specifying simulation modes first?" Yes, with the ShipFlightProfile contract above.
 - "Or both together?" Only the interface is co-spec'd, and it costs about half a page inside 18. The derivation and
   tuning live in their own doc, which — if it changes a formula or unit — becomes an Amendments to previous spec docs
   section with a Dev plan stage, per README.

 Note the actual coupling surface between the ship doc and mode A's flight model: four numbers (mass, thrust, max
 speed, turn rate) plus drag. Armor and weaponry have zero effect on how the ship flies — they belong with combat/game
 objects. You were bracing for a much bigger dependency than actually exists.

 Revised doc order I'd recommend

 ┌────────────────────────────────┬───────────────────────────────────────────────────────────────────────────────────┐
 │ Doc                            │ Scope                                                                             │
 ├────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────┤
 │ 18-tactical-modes.md           │ Core sim + mode A: world units, tick model, ShipFlightProfile contract, input,    │
 │                                │ flight model, camera, zoom, zone, parallax, degenerate-blueprint rules            │
 ├────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────┤
 │ 19-ui-widget-minimap.md        │ Minimap as a Widget, owns minimap config                                          │
 ├────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────┤
 │ 20-arcade-tactical-mode.md     │ Mode B                                                                            │
 ├────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────┤
 │ 21-ship-resources-and-stats.md │ Load a ship by resource id → sprite + sidecar json → validated model → derive     │
 │                                │ ShipFlightProfile; defines the new sidecar keys, level semantics, and later       │
 │                                │ upgrades/crew (spec 00's strategic view)                                          │
 ├────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────┤
 │ 22-tactical-game-objects.md    │ Asteroids, NPC ships, weapons, collection beams, damage — the first real consumer │
 │                                │ of armor and weaponry                                                             │
 └────────────────────────────────┴───────────────────────────────────────────────────────────────────────────────────┘

 That ordering also gives 21 a natural way to close spec 15's leftover level question, and is where "the player owns
 ships, and that state persists" finally gets answered — which spec 18 currently has to assume.

 One concrete suggestion while you're in there: give the sim a deterministic seed seam (random.Random injection, as
 starfield.generate(rng) does) even though nothing random is in mode A yet — asteroid spawning is around the corner in
 22, and retrofitting an rng seam into a physics module is a much worse day than reserving one now.
 
