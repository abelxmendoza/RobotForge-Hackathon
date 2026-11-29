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
    assert rep["thresholds"]["status"].startswith("proposed")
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
                        "friction_x2": "PASS", "limits_tightened_80pct": "FAIL"}
    tight = out["runs"][-1]
    outside = {x["joint"] for x in tight["facts"]["keyframe_joints_outside_range"]}
    assert {"left_knee_joint", "right_knee_joint"} <= outside


@pytest.mark.parametrize("seconds", [0.0, -1.0, 0.0004, float("nan")])
def test_durations_without_a_step_are_rejected(tmp_path, seconds):
    model = mg.build_model(_write(tmp_path))
    with pytest.raises(ValueError, match="no simulation step"):
        mg.run_stand(model, seconds=seconds)
