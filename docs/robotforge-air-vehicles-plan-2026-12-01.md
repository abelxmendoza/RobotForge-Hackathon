# RobotForge — Air Vehicles Plan

**Set by Abel, December 1, 2026.** RobotForge expands from ground robots to designing and verifying air vehicles of all kinds: drones, airplanes, jets, and eVTOL aircraft. The premise is Abel's: an aircraft with control laws and mission logic is a robot that flies — PX4 already treats it that way, and so does this plan.

## The spine (unchanged from RobotForge's core)

Every vehicle class runs the same pipeline:

1. **Design** — a parametric model: geometry, mass, propulsion, power.
2. **Simulate** — the design flies in PX4 SITL / Gazebo (or JSBSim where it fits better) before anything physical exists.
3. **Gate** — the design must pass a published pass/fail test suite for its class. No gate pass, no "verified" label.
4. **Evidence** — every performance number on the design card traces to a specific simulation run (the claims-audit pattern). Untraceable numbers get flagged, never smoothed.

The authorization-gate case study (a mission that cannot execute a critical step without explicit human release) applies across all classes as a mission-logic gate.

## Phase 1 — Multirotor drones (start here)

Everything needed already exists in Abel's stack: the PX4 SIH flight and failure-injection round trip ran end-to-end on October 29, 2026.

- Parametric quadcopter designer: frame size, motors, props, battery in → thrust-to-weight, hover throttle, and endurance estimates out.
- Generator emits a PX4 airframe configuration plus a Gazebo model from the parameters.
- Gate suite: takeoff, hover stability, waypoint mission, one-motor-out failure injection, low-battery RTL.
- Output: a verified design card — the template every later class copies.

## Phase 2 — Fixed-wing airplanes

- PX4 fixed-wing SITL with parametric wing/power loading checks at design time.
- Gate suite: takeoff roll, climb gradient, cruise efficiency, stall behavior and recovery, RTL and landing.
- Design space: trainers, survey planes, long-endurance wings — the classes where simulation predicts real behavior well.

## Phase 3 — VTOL and eVTOL

The class where verification is worth the most, because the transition between hover and wing-borne flight is where VTOL designs die.

- PX4 VTOL (standard and tiltrotor) as the simulation base.
- Gate suite: transition corridor, failed-transition recovery, motor-out hover, transition at altitude margins.
- eVTOL treated as scaled VTOL with passenger-class redundancy criteria applied at the gate level.

## Phase 4 — Jets (research track)

- Turbine aircraft in simulation (JSBSim flight dynamics with PX4 or a standalone control stack).
- Gate focus: high-speed envelope protection, energy management, flameout and recovery behavior.
- Honest status: open-source jet design tooling is the least mature of the four classes. This phase is exploration that feeds the gate library, not a product promise.

## Reality rails

- **Simulation and bench only.** Abel's standing rule: no real drone flight hours exist and none get claimed. Design cards say "verified in simulation" — that is the product's honesty and its selling point.
- Designing and simulating aircraft is unregulated work. Building and flying real jets or passenger eVTOLs is an FAA universe of its own and is **not** in this plan; if that day ever comes, it arrives as a partnership phase, written separately.
- Sequence discipline: one class at a time, Phase 1's design card is the template, and nothing skips its gate suite to look further along.

## First step

One parametric quadcopter, end to end: parameters in → PX4 airframe + Gazebo model out → gate suite run → verified design card published. When that loop runs clean, Phase 2 copies it.
