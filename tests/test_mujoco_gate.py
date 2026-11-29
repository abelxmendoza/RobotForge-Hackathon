"""MuJoCo stand gate: report format, invariants and the perturbation sweep."""
import json
import math

import pytest

from robotforge import model_sources as ms

mujoco = pytest.importorskip("mujoco")
from robotforge import mujoco_gate as mg  # noqa: E402

# A box "pelvis" on a freejoint with one limited, actuated hinge.
BOX = """<mujoco model="box">
 <compiler angle="radian"/>
 <option timestep="0.002"/>
 <worldbody>
  <geom name="floor" type="plane" size="2 2 0.1" friction="1 0.005 0.0001"/>
  <body name="pelvis" pos="0 0 {z}">
   <freejoint/>
   <geom type="box" size="0.2 0.2 0.05" mass="5" friction="1 0.005 0.0001"/>
   <body name="arm" pos="0 0 0.05">
    <joint name="elbow" type="hinge" axis="0 1 0" range="0 1" limited="true"/>
    <geom type="capsule" fromto="0 0 0 0.1 0 0" size="0.02" mass="0.2"/>
   </body>
  </body>
 </worldbody>
 <actuator><position joint="elbow" kp="50" forcerange="-20 20"/></actuator>
 <keyframe><key name="stand" qpos="0 0 {z} 1 0 0 0 0" ctrl="0"/></keyframe>
</mujoco>"""

GAZEBO_REPORT_KEYS = {"spec", "measurements", "verdict", "checks",
                      "suspects", "provenance"}
CHECK_KEYS = {"name", "commanded", "measured", "error", "unit", "verdict"}


def _write(tmp_path, z=0.05):
    path = tmp_path / "box.xml"
    path.write_text(BOX.format(z=z))
    return path


def _fake_manifest(path):
    return {"sources": {"mjcf": {
        "repo": "https://github.com/example/box", "commit": "0" * 40,
        "entry": path.name, "licence": {"spdx": "MIT"},
        "files": {path.name: {"sha256": ms.sha256_file(path)}}}}}


def _check(rep, name):
    return next(c for c in rep["checks"] if c["name"] == name)


def test_resting_box_passes_and_report_has_gazebo_shape(tmp_path):
    path = _write(tmp_path)
    rep = mg.gate_report("box", {"mjcf": path}, _fake_manifest(path), seconds=1.0)
    assert GAZEBO_REPORT_KEYS <= set(rep)
    assert all(CHECK_KEYS <= set(c) for c in rep["checks"])
    assert {c["name"] for c in rep["checks"]} == {
        "finite_state", "stand_height", "torso_tilt", "joint_limits"}
    assert rep["verdict"] == "PASS", rep["checks"]
    prov = rep["provenance"]
    assert prov["simulator"] == "MuJoCo"
    assert prov["simulator_version"] == mujoco.__version__
    assert prov["physics_max_step_s"] == pytest.approx(0.002)
    assert prov["inputs"]["mjcf"].startswith("https://github.com/example/box@")
    assert len(prov["input_sha256"]) == 64
    assert rep["thresholds"]["status"].startswith("adopted")
    json.dumps(rep)  # serialisable as a gate-report.json


def test_falling_body_fails_stand_height(tmp_path):
    model = mg.build_model(_write(tmp_path, z=0.6))
    res = mg.run_stand(model, seconds=1.0)
    by = {c.name: c for c in res["checks"]}
    assert by["stand_height"].verdict == "FAIL"
    assert by["finite_state"].verdict == "PASS"


def test_tightened_limits_put_keyframe_outside_range(tmp_path):
    path = _write(tmp_path)
    p = mg.Perturbation("tight", limit_scale=0.8)
    model = mg.build_model(path, p)
    jid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "elbow")
    assert model.jnt_range[jid] == pytest.approx([0.1, 0.9])
    rep = mg.gate_report("box", {"mjcf": path}, _fake_manifest(path),
                         seconds=0.5, perturbation=p)
    lim = _check(rep, "joint_limits")
    assert lim["verdict"] == "FAIL"
    assert lim["measured"] >= math.degrees(0.1) - 0.5
    assert rep["facts"]["keyframe_joints_outside_range"][0]["joint"] == "elbow"
    assert rep["why"]


def test_mass_and_friction_edits_reach_the_compiled_model(tmp_path):
    path = _write(tmp_path)
    base = mg.build_model(path)
    heavy = mg.build_model(path, mg.Perturbation("m", mass_scale=1.2))
    slick = mg.build_model(path, mg.Perturbation("f", friction_scale=0.3))
    assert heavy.body_mass.sum() == pytest.approx(base.body_mass.sum() * 1.2)
    assert slick.geom_friction[:, 0] == pytest.approx(base.geom_friction[:, 0] * 0.3)


def test_sweep_lists_every_case(tmp_path):
    path = _write(tmp_path)
    out = mg.sweep("box", {"mjcf": path}, _fake_manifest(path), seconds=0.5)
    assert [c["case"] for c in out["cases"]] == [p.name for p in mg.SWEEP]
    tight = next(c for c in out["cases"] if c["case"] == "limits_tightened_80pct")
    assert "joint_limits" in tight["failing_checks"]


def test_real_g1_sweep_when_cached():
    entries = ms.cached_entries("unitree-g1")
    if entries is None:
        pytest.skip("G1 model files not cached (robotforge fetch-models)")
    man = ms.load_manifest("unitree-g1")
    out = mg.sweep("unitree-g1", entries, man, seconds=5.0)
    verdicts = {c["case"]: c["verdict"] for c in out["cases"]}
    assert verdicts == {"baseline": "PASS", "mass_x0.8": "PASS",
                        "mass_x1.2": "PASS", "friction_x0.3": "PASS",
                        "friction_x2": "PASS", "limits_tightened_80pct": "FAIL",
                        "slope_downhill_5deg": "FAIL", "slope_uphill_5deg": "FAIL",
                        "slope_downhill_5deg_friction_x0.3": "FAIL",
                        "push_forward_50N_0.2s": "FAIL", "push_back_50N_0.2s": "FAIL",
                        "push_side_100N_0.2s": "MARGINAL"}
    tight = next(r for r in out["runs"]
                 if r["perturbation"]["name"] == "limits_tightened_80pct")
    outside = {x["joint"] for x in tight["facts"]["keyframe_joints_outside_range"]}
    assert {"left_knee_joint", "right_knee_joint"} <= outside


@pytest.mark.parametrize("seconds", [0.0, -1.0, 0.0004, float("nan")])
def test_durations_without_a_step_are_rejected(tmp_path, seconds):
    model = mg.build_model(_write(tmp_path))
    with pytest.raises(ValueError, match="no simulation step"):
        mg.run_stand(model, seconds=seconds)


def test_slope_tilts_gravity_and_tilt_is_measured_from_gravity(tmp_path):
    path = _write(tmp_path)
    model = mg.build_model(path, mg.Perturbation("s", slope_deg=10.0))
    g = model.opt.gravity
    assert math.degrees(math.atan2(g[0], -g[2])) == pytest.approx(10.0)
    assert float((g ** 2).sum()) ** 0.5 == pytest.approx(9.81)
    # A flat box on a 10 deg "slope" with grippy friction does not slide;
    # its body stays normal to the floor, i.e. 10 deg from plumb.
    res = mg.run_stand(model, seconds=0.5)
    tilt = next(c for c in res["checks"] if c.name == "torso_tilt")
    assert tilt.measured == pytest.approx(10.0, abs=0.5)


def test_push_is_applied_and_explained(tmp_path):
    path = _write(tmp_path)
    p = mg.Perturbation("shove", push_n=(400.0, 0.0), push_at_s=0.1, push_s=0.2)
    rep = mg.gate_report("box", {"mjcf": path}, _fake_manifest(path),
                         seconds=1.0, perturbation=p)
    assert rep["measurements"]["horizontal_drift_m"] > 0.05
    assert rep["measurements"]["push_impulse_ns"] == pytest.approx(80.0)
    assert list(rep["perturbation"]["push_n"]) == [400.0, 0.0]
    quiet = mg.gate_report("box", {"mjcf": path}, _fake_manifest(path), seconds=1.0)
    assert quiet["measurements"]["horizontal_drift_m"] < 0.01


def test_ankle_controller_needs_feet_and_ankle_actuators(tmp_path):
    model = mg.build_model(_write(tmp_path))
    with pytest.raises(ValueError, match="controller"):
        mg.run_stand(model, seconds=0.1, controller=mg.AnkleBalance())


def test_hold_is_the_default_and_is_recorded(tmp_path):
    path = _write(tmp_path)
    rep = mg.gate_report("box", {"mjcf": path}, _fake_manifest(path), seconds=0.2)
    assert rep["controller"] == {"name": "hold"}
    assert mg.CONTROLLERS["hold"] is None


def test_real_g1_ankle_controller_when_cached():
    entries = ms.cached_entries("unitree-g1")
    if entries is None:
        pytest.skip("G1 model files not cached (robotforge fetch-models)")
    man = ms.load_manifest("unitree-g1")
    out = mg.sweep("unitree-g1", entries, man, seconds=5.0,
                   controller=mg.CONTROLLERS["ankle"])
    verdicts = {c["case"]: c["verdict"] for c in out["cases"]}
    # The controller keeps the G1 up through the slopes and the 50 N pushes
    # that knock the keyframe hold over; the side push is still MARGINAL.
    assert verdicts["baseline"] == "PASS"
    assert verdicts["push_forward_50N_0.2s"] == "PASS"
    assert verdicts["push_back_50N_0.2s"] == "PASS"
    for case in ("slope_downhill_5deg", "slope_uphill_5deg",
                 "slope_downhill_5deg_friction_x0.3", "push_side_100N_0.2s"):
        assert verdicts[case] == "MARGINAL", case
    assert verdicts["limits_tightened_80pct"] == "FAIL"
    assert out["runs"][0]["controller"]["name"] == "ankle"


def test_push_impulse_counts_only_executed_steps(tmp_path):
    path = _write(tmp_path)
    p = mg.Perturbation("cut", push_n=(50.0, 0.0), push_at_s=1.0, push_s=0.2)
    rep = mg.gate_report("box", {"mjcf": path}, _fake_manifest(path),
                         seconds=1.1, perturbation=p)
    assert rep["measurements"]["push_impulse_ns"] == pytest.approx(5.0)
