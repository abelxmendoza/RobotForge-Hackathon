# Parametric quadcopter (Air Vehicles Plan, Phase 1)

Parameters in, design card out:

```
params JSON ──> robotforge quad design ──> estimates + PX4 airframes (SIH, Gazebo) + Gazebo model
            ──> robotforge quad gate   ──> 5 flights in PX4 SITL, one ULog each, judged from the log
            ──> robotforge quad card   ──> design card: every number MEASURED (run id + ULog sha256),
                                           INPUT, or UNTRACED with the reason
```

Simulation only. No real flight hours exist and none are claimed. A card says
"Verified in simulation" only when all five gates pass in runs made from the
exact params on the card (same params sha256).

## 1. Design

```
robotforge quad design catalog/air/rf-q450.json --out build/q450
```

Params: frame (motor-to-motor diagonal, mass, body box), motors (KV, mass,
max electrical power, optional datasheet `max_thrust_g`), props (diameter,
pitch, mass, C_T, C_Q), battery (cells, mAh, mass, usable fraction),
avionics and payload mass, efficiencies. See `catalog/air/rf-q450.json`.

Estimates (`src/robotforge/quad.py`), all first-order and labelled as estimates:

| Output | Model |
| --- | --- |
| max thrust per motor | min(rpm-limited `C_T·ρ·n²·D⁴`, power-limited momentum theory), or the datasheet number |
| thrust-to-weight | 4·T_max / (m·g) |
| hover thrust fraction | m·g / (4·T_max) |
| hover power, current | momentum theory / figure of merit / motor+ESC efficiency |
| endurance | usable Wh / hover W |
| inertia | body box + motors/props as point masses |

Pre-sim findings: T/W under 1.5 is an ERROR, under 2 a WARN; hover above 60 %
of max thrust is a WARN; props that overlap are an ERROR.

Generated files:

- `px4/22100_rf_<slug>_sih` — PX4 v1.15 SITL airframe for SIH (PX4's built-in
  rigid-body simulator). `SIH_MASS`, inertia, `SIH_T_MAX`, `SIH_Q_MAX`, arm
  lengths, rotor geometry (`CA_ROTOR*`), `MPC_THR_HOVER`. This is what the
  gates fly.
- `px4/22101_gz_rf_<slug>` — the same design for Gazebo Sim (`SIM_GZ_EC_*`).
- `gazebo/rf_<slug>/model.sdf` + `model.config` — x500-style Gazebo Sim model
  with `MulticopterMotorModel` plugins (motor constant from T_max/ω_max²).
- Both airframes carry the design's safety config: `COM_LOW_BAT_ACT 3`
  (return at critical battery), `CA_FAILURE_MODE 1`, `FD_ACT_EN 1`.

## 2. Gate suite

```
robotforge quad gate catalog/air/rf-q450.json \
    --px4-build ~/PX4-Autopilot/build/px4_sitl_default --runs runs/q450
```

Needs PX4-Autopilot **v1.15.4** built with `make px4_sitl_default`, plus
`pip install pymavlink pyulog`, with **`tools/px4/sih-motor-failure.patch`**
applied (see below). Each gate starts a fresh PX4 process, flies over MAVLink
(udp 14540), and is judged from that process's ULog using SIH's ground-truth
topics. Each run folder holds `run.json` (metrics, checks, verdict,
provenance: PX4 version, patch hash, airframe hash, harness params,
thresholds) and the ULog whose sha256 `run.json` records.

| Gate | Flight | Graded |
| --- | --- | --- |
| takeoff | climb to 10 m | final altitude error ≤ 0.5 m, 95 % in ≤ 15 s, overshoot ≤ 1 m, tilt ≤ 10° from liftoff (spool-up tilt on the ground reported, not graded) |
| hover | 30 s hold at 10 m, from 5 s after takeoff | horizontal ≤ 1.5 m, vertical ≤ 1.0 m, tilt ≤ 5° (ground truth); hover fraction within 15 % of the estimate |
| mission | 40 m square at 15 m, then RTL | 4/4 waypoints, cross-track ≤ 2 m, disarmed ≤ 240 s, lands ≤ 1.5 m from home |
| motor_out | motor 1 cut at 30 m | PX4 flags the failure ≤ 3 s; impact ≤ 30 m from the failure point. Impact speed reported, not graded |
| low_battery_rtl | hold 60 m out while the battery drains | RTL only once battery ≤ low threshold, ≤ 6 s after critical, lands ≤ 2 m from home |

**Thresholds were adopted by Abel on 2026-12-03.** They were written down on
2026-12-02 before the first flight. After 4 runs per gate he adopted them with
three changes: hover limits widened from 0.5 m / 0.3 m / 3° to 1.5 m / 1.0 m /
5° (SIH's simulated sensor noise moves PX4's own estimate about 0.6 m, so the
truth track can't hold 0.5 m), takeoff tilt graded from liftoff (one run in
four tipped 12° on the ground during spool-up), and the low-battery RTL delay
raised from 5 s to 6 s (PX4 waits its own 5 s `COM_BAT_ACT_T` grace before
acting, so runs landed at 4.7 to 5.1 s). They are not changed to make a
design pass.

**Motor-out on a quadcopter.** A quad cannot keep flying on three motors under
stock PX4 (yaw is lost). The gate grades containment: the failure is flagged
and the vehicle comes down near where it failed, no fly-away.

**The SIH patch.** Stock SIH ignores `MAV_CMD_INJECT_FAILURE`: the command is
acknowledged but the motor keeps making thrust (the first motor-out run showed
this). `tools/px4/sih-motor-failure.patch` makes SIH zero a motor's thrust on
"motor N off", the way PX4's SimulatorMavlink does for external simulators.
Each run records the hash of the PX4 diff it flew with. Changing a motor's
output function mid-flight (`PWM_MAIN_FUNCn`) does not work either: PX4 only
applies it when disarmed.

**What SIH models.** Rigid body, first-order motors, thrust linear in the
command, linear drag, ground contact, PX4's simulated sensor noise. Not
modelled: prop aerodynamics, battery sag, power draw, wind. So power and
endurance stay UNTRACED on the card, and T/W is only checked indirectly (the
measured hover fraction).

## 3. Design card

```
robotforge quad card catalog/air/rf-q450.json runs/q450 --out card.json
```

`src/robotforge/quad_card.py`. Every number has a status: MEASURED (run id,
ULog sha256, metric key), INPUT, or UNTRACED (with the reason). Runs made
from different params are ignored and listed. This card shape is the template
Phase 2 (fixed-wing) copies.

## Gazebo

The Gazebo model and airframe are generated and checked (XML parses, 4 motor
plugins, masses sum to the design) but were **not flown**: the cloud
container that ran the SIH gates cannot install Gazebo. To fly them on
scythe (Ubuntu, Gazebo Harmonic, PX4 v1.15.4):

```
cp -r build/q450/gazebo/rf_q450 PX4-Autopilot/Tools/simulation/gz/models/
cp build/q450/px4/22101_gz_rf_q450 PX4-Autopilot/ROMFS/px4fmu_common/init.d-posix/airframes/
# add the file name to that folder's CMakeLists.txt, then:
make px4_sitl gz_rf_q450
```

A Gazebo gate run is a follow-up; until then the card says the Gazebo model
was not flown.
