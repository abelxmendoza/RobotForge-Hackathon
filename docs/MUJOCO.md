# MuJoCo backend (works on an Apple Silicon Mac)

Gazebo's rendering sensors are unreliable on macOS, so the Mac path is
MuJoCo plus pure Python. Nothing here touches the Gazebo gate
(`robotforge run-gate`), which still runs on Linux.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[mujoco]'
```

Headless runs (everything below) use plain `python`. Only MuJoCo's
interactive viewer needs `mjpython` on macOS.

## Official model files

`catalog/models/unitree-g1.json` pins the G1's two official
descriptions: the source repository, the exact commit, the licence (its
LICENSE file's sha256 and opening lines) and the sha256 of every file.

| | Repository | File | Licence |
|---|---|---|---|
| MJCF | google-deepmind/mujoco_menagerie | `unitree_g1/g1.xml` (+ `scene.xml`, 35 meshes) | BSD-3-Clause |
| URDF | unitreerobotics/unitree_ros | `robots/g1_description/g1_29dof_rev_1_0.urdf` | BSD-3-Clause |

Menagerie's README says its `g1.xml` is derived from unitree_ros's
`g1_29dof_rev_1_0.xml`, so the URDF of the same revision is pinned as its
counterpart. The manifest is written by `tools/import_g1_mujoco.py` from
the files themselves; no number in it is typed by hand. Meshes are not
committed:

```bash
robotforge fetch-models unitree-g1     # into ~/.cache/robotforge/models, every sha256 checked
```

`ROBOTFORGE_MODEL_CACHE` or `--cache` moves the cache. A file whose hash
does not match is refused.

## Model-literacy check

```bash
robotforge model-check unitree-g1 --out g1-model-check.json
```

Lists every difference between the URDF and the MJCF: joints in one file
only, joint type, limits, effort (URDF `<limit effort>` against the MJCF
actuator `forcerange`), link masses, fixed links MuJoCo merged or dropped,
and total mass. Each difference is labelled `rounding` (at most 1e-5,
same value printed to fewer digits), `substantive` or `structural`.
A difference is a finding about the published files, not about which one
matches the hardware. Recorded result: `catalog/model-checks/unitree-g1.json`.

## Stand gate and perturbation sweep

```bash
robotforge mujoco-gate unitree-g1 --seconds 5 --out g1-stand.json
robotforge mujoco-gate unitree-g1 --sweep --out g1-sweep.json
```

The model starts at its own `stand` keyframe and its own position
actuators hold that keyframe's ctrl. No controller is added and no gain
is changed. Checks: `finite_state` (no NaN/Inf, no MuJoCo instability
warning), `stand_height` (pelvis drop), `torso_tilt`, `joint_limits`
(largest hinge excursion past its range). The report has the Gazebo gate
report's keys (`spec`, `measurements`, `verdict`, `checks`, `suspects`,
`provenance`), with `provenance.simulator` = `MuJoCo`.

The thresholds (height 5/10 %, tilt 5/10°, limit excursion 0.5/2°) were
adopted on 2026-11-29; each report carries them and their status.

`--sweep` reruns the gate with all masses ×0.8 and ×1.2, all sliding
friction ×0.3 and ×2, and every hinge range tightened to 80 % about its
midpoint. It then disturbs the stand: a 5° slope downhill and uphill
(gravity tilted by the slope), the downhill slope with friction ×0.3,
and 0.2 s pushes on the pelvis (50 N forward, 50 N back, 100 N
sideways). It lists which cases fail and why. Recorded result:
`catalog/model-checks/unitree-g1-mujoco-stand-sweep.json`.

What the G1 sweep shows: mass and friction changes on flat ground pass,
but the model falls on a 5° slope either way and under a 50 N, 0.2 s
push forward or back; a 100 N sideways push tilts it 5.7° (MARGINAL).
The stand has only the model's position hold on its keyframe, with no
balance controller, so it rides on the feet's support area alone. It
tips long before it could slide, which is why friction ×0.3 changes
nothing. These are findings about that control, not about the hardware.

### With a balance controller

```bash
robotforge mujoco-gate unitree-g1 --sweep --controller ankle
```

`--controller ankle` adds `AnkleBalance`, a minimal "ankle strategy":
each step it measures how far the centre of mass sits ahead of the
centre of the feet's contact points (perpendicular to gravity) and adds
`5 × offset + 0.5 × rate` rad to both ankle-pitch targets. Same
actuators, gains and force limits; it does not step and does not act
sideways. The default stays `hold`.

| Case | hold | ankle |
|---|---|---|
| baseline, mass ±20 %, friction ×0.3 / ×2 | PASS | PASS |
| limits tightened to 80 % | FAIL | FAIL |
| 5° downhill / uphill (and downhill, friction ×0.3) | FAIL | MARGINAL (≈5.5° tilt) |
| 50 N push forward / back, 0.2 s | FAIL | PASS |
| 100 N push sideways, 0.2 s | MARGINAL | MARGINAL |

Outside the sweep, with the ankle controller it stays up to about 6°
uphill and 8° downhill and through a 75 N forward push; 75 N backward
still knocks it over. Recorded:
`catalog/model-checks/unitree-g1-mujoco-stand-sweep-ankle.json`.

A stand result is evidence beside the Robodex badge, not a gate badge:
the G1 stays NOT_GATED.

## Viewer (macOS)

```bash
mjpython -m mujoco.viewer --mjcf "$(robotforge fetch-models unitree-g1 | sed -n 's/^mjcf: \(.*\) (all.*/\1/p')"
```
