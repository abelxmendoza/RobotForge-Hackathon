"""MuJoCo gate backend: a headless stand gate for an official MJCF.

Runs on a Mac without Gazebo (MuJoCo's headless stepping needs no
renderer, so plain ``python`` works; only the interactive viewer needs
``mjpython`` on macOS). The report uses the Gazebo gate's shape —
``verdict``, ``checks`` (name / commanded / measured / error / unit /
verdict), ``suspects``, ``provenance`` — so the same readers work.

The stand gate
--------------
The model is reset to its own keyframe (``stand``) and its own
actuators are commanded to that keyframe's ``ctrl`` — the model's
default control. For the Menagerie G1 those are joint position
actuators (kp=500, critically damped, effort clipped at each joint's
``forcerange``); Menagerie's README notes they "need tuning". Nothing
here adds a controller or changes a gain. Then it steps for N seconds
and checks:

- ``finite_state``  every qpos/qvel stays finite (no NaN/Inf) and
                    MuJoCo raises no instability warning.
- ``stand_height``  the lowest pelvis height over the run, against the
                    keyframe's pelvis height (percent drop).
- ``torso_tilt``    the largest tilt of the pelvis's up axis from
                    vertical (degrees).
- ``joint_limits``  the largest excursion of any hinge beyond its range
                    (degrees). MuJoCo's limits are soft, so a small
                    excursion is normal.

Thresholds (``StandThresholds``) were proposed on 2026-11-29 and
adopted by Abel the same day. Height and tilt reuse the drive/turn gate's
bands (5/10 % and 5/10 degrees); the joint-limit band is new.

The perturbation sweep re-runs the stand gate with the model edited
before compiling (MjSpec): all body masses and inertias ×0.8 / ×1.2,
every geom's sliding friction ×0.3 / ×2, and every hinge range tightened
to 80 % of its width about its midpoint. It also disturbs the stand:
a 5° slope downhill and uphill (gravity tilted by the slope angle, which
is the same physics as an inclined floor), the downhill slope with
friction ×0.3, and a 0.2 s horizontal push on the pelvis (50 N forward,
50 N back, 100 N sideways) starting at t = 1 s. Tilt is measured from
gravity's "up", so standing plumb on a slope reads 0. Each case's report
says which checks failed and the computed facts behind them (keyframe
joints outside a tightened range, actuators at their force limit, the
disturbance the stand had to ride out).
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, asdict
from pathlib import Path

from . import __version__
from .gate import FAIL, MARGINAL, PASS, CheckResult, GateReport, sim_provenance

MUJOCO_SCOPE = (
    "simulated result: the official MJCF held its own standing keyframe "
    "under its own actuators in MuJoCo for the stated time; it is not a "
    "hardware test and not a walking or balance-recovery test, and the "
    "actuator gains are the model file's own")


@dataclass(frozen=True)
class StandThresholds:
    height_drop_pass_pct: float = 5.0
    height_drop_fail_pct: float = 10.0
    tilt_pass_deg: float = 5.0
    tilt_fail_deg: float = 10.0
    limit_excursion_pass_deg: float = 0.5
    limit_excursion_fail_deg: float = 2.0
    status: str = "adopted 2026-11-29"


DEFAULT_STAND = StandThresholds()


@dataclass(frozen=True)
class Perturbation:
    name: str = "baseline"
    mass_scale: float = 1.0
    friction_scale: float = 1.0
    limit_scale: float = 1.0      # fraction of each hinge range kept
    slope_deg: float = 0.0        # floor slope, as gravity tilted about world y
    push_n: tuple = (0.0, 0.0)    # horizontal force (x, y) N on the base body
    push_at_s: float = 1.0        # when the push starts
    push_s: float = 0.2           # how long it lasts


@dataclass(frozen=True)
class AnkleBalance:
    """A minimal sagittal "ankle strategy" balance controller.

    Each step it measures how far the whole-body centre of mass sits
    ahead of the centre of the feet's contact geoms, in the plane
    perpendicular to gravity, and adds ``kp * offset + kd * rate`` (rad)
    to both ankle-pitch position targets on top of the keyframe ctrl.
    Nothing else changes: same actuators, same gains, same force limits.
    It does not step, and it does not act sideways: ankle-roll feedback
    made the side push worse in trials on the G1, so it is left out.
    Gains kp = 5 rad/m, kd = 0.5 rad·s/m were picked by hand on
    2026-11-29 from a short sweep (2..20 rad/m); 10 and up oscillated."""
    feet: tuple = ("left_ankle_roll_link", "right_ankle_roll_link")
    pitch_actuators: tuple = ("left_ankle_pitch_joint", "right_ankle_pitch_joint")
    kp: float = 5.0
    kd: float = 0.5


HOLD = None                     # the default: keyframe position hold only
CONTROLLERS = {"hold": HOLD, "ankle": AnkleBalance()}


SWEEP = (
    Perturbation("baseline"),
    Perturbation("mass_x0.8", mass_scale=0.8),
    Perturbation("mass_x1.2", mass_scale=1.2),
    Perturbation("friction_x0.3", friction_scale=0.3),
    Perturbation("friction_x2", friction_scale=2.0),
    Perturbation("limits_tightened_80pct", limit_scale=0.8),
    # Disturbances that make the stand do work (added 2026-11-29).
    Perturbation("slope_downhill_5deg", slope_deg=5.0),
    Perturbation("slope_uphill_5deg", slope_deg=-5.0),
    Perturbation("slope_downhill_5deg_friction_x0.3", slope_deg=5.0, friction_scale=0.3),
    Perturbation("push_forward_50N_0.2s", push_n=(50.0, 0.0)),
    Perturbation("push_back_50N_0.2s", push_n=(-50.0, 0.0)),
    Perturbation("push_side_100N_0.2s", push_n=(0.0, 100.0)),
)


def _mujoco():
    try:
        import mujoco  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - exercised without mujoco
        raise RuntimeError("the MuJoCo backend needs the mujoco package: "
                           "pip install 'robotforge[mujoco]'") from exc
    return mujoco


def _band(err: float, pass_at: float, fail_at: float) -> str:
    if err <= pass_at:
        return PASS
    return FAIL if err > fail_at else MARGINAL


def build_model(mjcf: Path, p: Perturbation = Perturbation()):
    """Compile the MJCF with the perturbation applied to the spec, so
    derived quantities (actuator ranges that inherit a joint's range,
    body inertias) follow the edit."""
    mujoco = _mujoco()
    import numpy as np  # noqa: PLC0415
    spec = mujoco.MjSpec.from_file(str(mjcf))
    if p.mass_scale != 1.0:
        for b in spec.bodies:
            if b.name == "world":
                continue
            b.mass = b.mass * p.mass_scale
            b.inertia = [v * p.mass_scale for v in b.inertia]
            b.fullinertia = [v * p.mass_scale for v in b.fullinertia]
        # Bodies without an explicit <inertial> take mass from their geoms.
        for g in spec.geoms:
            g.density = g.density * p.mass_scale
            if not math.isnan(g.mass):
                g.mass = g.mass * p.mass_scale
    if p.friction_scale != 1.0:
        for g in spec.geoms:
            f = list(g.friction)
            f[0] *= p.friction_scale
            g.friction = f
    if p.limit_scale != 1.0:
        for j in spec.joints:
            if j.type == mujoco.mjtJoint.mjJNT_HINGE:
                lo, hi = j.range
                if hi > lo:
                    mid, half = (lo + hi) / 2, (hi - lo) / 2 * p.limit_scale
                    j.range = [mid - half, mid + half]
    model = spec.compile()
    if p.slope_deg:
        # Tilting gravity by the slope angle is the same physics as standing
        # on a floor inclined by that angle (robot facing +x, downhill to +x).
        g = float(np.linalg.norm(model.opt.gravity))
        a = math.radians(p.slope_deg)
        model.opt.gravity[:] = [g * math.sin(a), 0.0, -g * math.cos(a)]
    return model


def model_inputs_hash(files: dict[str, dict]) -> str:
    canon = "\n".join(f"{k} {v['sha256']}" for k, v in sorted(files.items()))
    return hashlib.sha256(canon.encode()).hexdigest()


def run_stand(model, *, seconds: float = 5.0, keyframe: str = "stand",
              base_body: str = "pelvis",
              thresholds: StandThresholds = DEFAULT_STAND,
              perturbation: Perturbation = Perturbation(),
              controller: AnkleBalance | None = HOLD) -> dict:
    """Step the compiled model from its keyframe with its keyframe ctrl
    held, and return measurements + graded checks."""
    mujoco = _mujoco()
    import numpy as np  # mujoco depends on numpy  # noqa: PLC0415

    kid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_KEY, keyframe)
    if kid < 0:
        raise ValueError(f"model has no keyframe {keyframe!r}")
    bid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, base_body)
    if bid < 0:
        raise ValueError(f"model has no body {base_body!r}")
    data = mujoco.MjData(model)
    mujoco.mj_resetDataKeyframe(model, data, kid)
    mujoco.mj_forward(model, data)
    ctrl = data.ctrl.copy()
    h0 = float(data.xpos[bid][2])
    xy0 = data.xpos[bid][:2].copy()

    hinges = [j for j in range(model.njnt)
              if model.jnt_type[j] == mujoco.mjtJoint.mjJNT_HINGE
              and model.jnt_limited[j]]
    adr = model.jnt_qposadr[hinges]
    lo, hi = model.jnt_range[hinges, 0], model.jnt_range[hinges, 1]
    names = [mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_JOINT, j) for j in hinges]

    # Facts about the starting pose itself (used to explain failures).
    q0 = data.qpos[adr]
    start_outside = [{"joint": names[i], "keyframe_rad": round(float(q0[i]), 6),
                      "range_rad": [round(float(lo[i]), 6), round(float(hi[i]), 6)]}
                     for i in range(len(hinges)) if q0[i] < lo[i] or q0[i] > hi[i]]

    frc = model.actuator_forcerange
    limited = model.actuator_forcelimited.astype(bool)
    sat_steps = np.zeros(model.nu, dtype=int)

    n = int(round(seconds / model.opt.timestep)) if math.isfinite(seconds) else 0
    if n < 1:
        raise ValueError(f"--seconds {seconds} runs no simulation step "
                         f"(timestep {model.opt.timestep} s); a gate needs at least one")
    nonfinite_steps = 0
    min_h, max_tilt, max_exc = h0, 0.0, 0.0
    exc_joint = None
    up = -model.opt.gravity / np.linalg.norm(model.opt.gravity)
    push = perturbation
    k0 = int(round(push.push_at_s / model.opt.timestep))
    k1 = k0 + max(1, int(round(push.push_s / model.opt.timestep)))
    pushing = any(push.push_n)
    impulse = 0.0                 # N·s actually delivered by executed steps
    if controller is not None:
        fids = [mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, f) for f in controller.feet]
        aids = [mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, a)
                for a in controller.pitch_actuators]
        if min(fids + aids) < 0:
            raise ValueError(f"model lacks the controller's feet {controller.feet} "
                             f"or actuators {controller.pitch_actuators}")
        foot_geoms = [g for g in range(model.ngeom) if model.geom_bodyid[g] in fids
                      and (model.geom_contype[g] or model.geom_conaffinity[g])]
        fwd = np.array([1.0, 0.0, 0.0]) - up[0] * up
        fwd /= np.linalg.norm(fwd)
        prev_off = None
    for k in range(n):
        data.ctrl[:] = ctrl
        if controller is not None:
            off = float((data.subtree_com[bid] - data.geom_xpos[foot_geoms].mean(axis=0)) @ fwd)
            rate = 0.0 if prev_off is None else (off - prev_off) / model.opt.timestep
            prev_off = off
            for a in aids:
                data.ctrl[a] = ctrl[a] + controller.kp * off + controller.kd * rate
        if pushing:
            on = k0 <= k < k1
            data.xfrc_applied[bid, :2] = push.push_n if on else (0.0, 0.0)
            if on:
                impulse += math.hypot(*push.push_n) * model.opt.timestep
        mujoco.mj_step(model, data)
        if not (np.isfinite(data.qpos).all() and np.isfinite(data.qvel).all()):
            nonfinite_steps += 1
            break
        h = float(data.xpos[bid][2])
        min_h = min(min_h, h)
        # Tilt is measured from "up" as gravity defines it, so on a slope a
        # robot standing plumb reads 0 rather than the slope angle.
        R = data.xmat[bid]
        up_z = float(R[2] * up[0] + R[5] * up[1] + R[8] * up[2])
        max_tilt = max(max_tilt, math.degrees(math.acos(max(-1.0, min(1.0, up_z)))))
        q = data.qpos[adr]
        exc = np.maximum(lo - q, q - hi)
        i = int(np.argmax(exc))
        if exc[i] > max_exc:
            max_exc, exc_joint = float(exc[i]), names[i]
        if model.nu:
            f = np.abs(data.actuator_force)
            sat_steps += (limited & (f >= 0.99 * np.maximum(np.abs(frc[:, 0]), np.abs(frc[:, 1])))).astype(int)

    warn = {}
    for name in dir(mujoco.mjtWarning):
        if name.startswith("mjWARN_") and name != "mjWARN_NUMWARNING":
            i = int(getattr(mujoco.mjtWarning, name))
            if i < len(data.warning) and data.warning[i].number:
                warn[name] = int(data.warning[i].number)
    unstable = nonfinite_steps > 0 or any(k in warn for k in
                                          ("mjWARN_BADQACC", "mjWARN_BADQPOS", "mjWARN_BADQVEL"))
    t = thresholds
    drop_pct = round(max(0.0, (h0 - min_h) / h0 * 100.0), 3)
    checks = [
        CheckResult("finite_state", 0.0, float(nonfinite_steps), float(nonfinite_steps),
                    "non-finite steps", FAIL if unstable else PASS),
        CheckResult("stand_height", round(h0, 6), round(min_h, 6), drop_pct, "%",
                    _band(drop_pct, t.height_drop_pass_pct, t.height_drop_fail_pct)),
        CheckResult("torso_tilt", 0.0, round(max_tilt, 3), round(max_tilt, 3), "deg",
                    _band(max_tilt, t.tilt_pass_deg, t.tilt_fail_deg)),
        CheckResult("joint_limits", 0.0, round(math.degrees(max(0.0, max_exc)), 3),
                    round(math.degrees(max(0.0, max_exc)), 3), "deg",
                    _band(math.degrees(max(0.0, max_exc)),
                          t.limit_excursion_pass_deg, t.limit_excursion_fail_deg)),
    ]
    act_names = [mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_ACTUATOR, a)
                 for a in range(model.nu)]
    saturated = [{"actuator": act_names[a], "share_of_run": round(sat_steps[a] / max(n, 1), 3)}
                 for a in range(model.nu) if sat_steps[a] / max(n, 1) >= 0.05]
    return {
        "checks": checks,
        "measurements": {
            "seconds": seconds, "steps": n, "timestep_s": model.opt.timestep,
            "keyframe": keyframe, "base_body": base_body,
            "pelvis_height_start_m": round(h0, 6),
            "pelvis_height_min_m": round(min_h, 6),
            "pelvis_height_end_m": round(float(data.xpos[bid][2]), 6),
            "horizontal_drift_m": round(float(np.linalg.norm(data.xpos[bid][:2] - xy0)), 6),
            "max_tilt_deg": round(max_tilt, 3),
            "max_limit_excursion_deg": round(math.degrees(max(0.0, max_exc)), 3),
            "max_limit_excursion_joint": exc_joint if max_exc > 0 else None,
            "total_mass_kg": round(float(model.body_mass.sum()), 6),
            "gravity_m_s2": [round(float(v), 6) for v in model.opt.gravity],
            "push_impulse_ns": round(impulse, 6),
            "mujoco_warnings": warn,
        },
        "facts": {
            "keyframe_joints_outside_range": start_outside,
            "actuators_at_force_limit": saturated,
        },
    }


def _why(result: dict, perturbation: Perturbation = Perturbation(),
         controller: AnkleBalance | None = HOLD) -> list[str]:
    """Plain reasons for each failing/marginal check, from computed facts."""
    out = []
    m, f = result["measurements"], result["facts"]
    bad = {c.name: c for c in result["checks"] if c.verdict != PASS}
    if "finite_state" in bad:
        out.append(f"simulation went unstable (warnings: {m['mujoco_warnings'] or 'non-finite state'})")
    if "stand_height" in bad:
        out.append(f"pelvis fell from {m['pelvis_height_start_m']} m to "
                   f"{m['pelvis_height_min_m']} m, tilting {m['max_tilt_deg']}°")
    elif "torso_tilt" in bad:
        out.append(f"pelvis tilted {m['max_tilt_deg']}° from vertical while its "
                   f"height held at {m['pelvis_height_min_m']} m or more")
    p = perturbation
    if (p.slope_deg or any(p.push_n)) and ("stand_height" in bad or "torso_tilt" in bad):
        what = (f"a {abs(p.slope_deg):g}° {'downhill' if p.slope_deg > 0 else 'uphill'} slope"
                if p.slope_deg else
                f"a {math.hypot(*p.push_n):g} N push for {p.push_s:g} s")
        if controller is None:
            out.append(f"{what}: the only control is the model's position hold on the "
                       "keyframe, with no balance controller to move the centre of mass "
                       "or take a step, so the stand rides on the feet's support area alone")
        else:
            out.append(f"{what}: the ankle-pitch balance correction was not enough; "
                       "it cannot step and does not act sideways")
    if "joint_limits" in bad:
        out.append(f"{m['max_limit_excursion_joint']} went "
                   f"{m['max_limit_excursion_deg']}° past its range")
    if f["keyframe_joints_outside_range"]:
        js = ", ".join(x["joint"] for x in f["keyframe_joints_outside_range"])
        out.append(f"the stand keyframe puts {js} outside the (perturbed) range, "
                   "so the limit constraint and the clipped position command fight the pose")
    if f["actuators_at_force_limit"] and bad:
        js = ", ".join(f"{x['actuator']} ({x['share_of_run']:.0%})"
                       for x in f["actuators_at_force_limit"][:6])
        out.append(f"actuators at their force limit for part of the run: {js}")
    return out


def gate_report(robot: str, entries: dict, manifest: dict, *,
                seconds: float = 5.0, perturbation: Perturbation = Perturbation(),
                thresholds: StandThresholds = DEFAULT_STAND,
                controller: AnkleBalance | None = HOLD) -> dict:
    mujoco = _mujoco()
    model = build_model(entries["mjcf"], perturbation)
    res = run_stand(model, seconds=seconds, thresholds=thresholds,
                    perturbation=perturbation, controller=controller)
    rep = GateReport(checks=res["checks"], suspects=[])
    src = manifest["sources"]["mjcf"]
    doc = {
        "spec": robot,
        "gate": "mujoco_stand",
        "perturbation": asdict(perturbation),
        "control": ("model's own actuators commanded to the 'stand' keyframe "
                    "ctrl; no controller added, no gain changed") if controller is None
                   else ("keyframe ctrl plus the AnkleBalance correction on both ankle "
                         "pitch targets; actuator gains and force limits unchanged"),
        "controller": {"name": "hold"} if controller is None
                      else {"name": "ankle", **asdict(controller)},
        "thresholds": asdict(thresholds),
        "measurements": res["measurements"],
        "facts": res["facts"],
        **rep.to_dict(),
        "why": _why(res, perturbation, controller),
        "provenance": sim_provenance(
            simulator="MuJoCo", simulator_version=mujoco.__version__,
            max_step_s=float(model.opt.timestep),
            robotforge_version=__version__,
            inputs={"mjcf": f"{src['repo']}@{src['commit']}/{src['entry']}",
                    "licence": src["licence"]["spdx"]},
            input_sha256=model_inputs_hash(src["files"]),
            scope=MUJOCO_SCOPE),
    }
    return doc


def sweep(robot: str, entries: dict, manifest: dict, *, seconds: float = 5.0,
          cases=SWEEP, thresholds: StandThresholds = DEFAULT_STAND,
          controller: AnkleBalance | None = HOLD) -> dict:
    runs = [gate_report(robot, entries, manifest, seconds=seconds,
                        perturbation=p, thresholds=thresholds, controller=controller)
            for p in cases]
    return {
        "spec": robot, "gate": "mujoco_stand_sweep", "seconds": seconds,
        "controller": "hold" if controller is None else "ankle",
        "cases": [{"case": r["perturbation"]["name"], "verdict": r["verdict"],
                   "failing_checks": [c["name"] for c in r["checks"] if c["verdict"] != PASS],
                   "why": r["why"]} for r in runs],
        "runs": runs,
    }
