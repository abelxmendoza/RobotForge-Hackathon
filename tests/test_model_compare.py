"""Model-literacy check: URDF vs MJCF differences are all listed."""
import pytest

from robotforge import model_compare as mc
from robotforge import model_sources as ms

URDF = """<robot name="r">
 <link name="base"><inertial><mass value="2.0"/></inertial></link>
 <link name="thigh"><inertial><mass value="1.0"/></inertial></link>
 <link name="hand"><inertial><mass value="0.5"/></inertial></link>
 <link name="cap"><inertial><mass value="0.25"/></inertial></link>
 <link name="extra"><inertial><mass value="0.1"/></inertial></link>
 <joint name="floating_base_joint" type="floating"><parent link="world"/><child link="base"/></joint>
 <joint name="hip" type="revolute"><parent link="base"/><child link="thigh"/>
   <limit lower="-1.0" upper="1.0" effort="35" velocity="10"/></joint>
 <joint name="wrist" type="revolute"><parent link="thigh"/><child link="hand"/>
   <limit lower="-0.5" upper="0.5" effort="5" velocity="10"/></joint>
 <joint name="cap_fix" type="fixed"><parent link="hand"/><child link="cap"/></joint>
 <joint name="urdf_only" type="prismatic"><parent link="hand"/><child link="extra"/>
   <limit lower="0" upper="0.1" effort="1" velocity="1"/></joint>
</robot>"""

MJCF = """<mujoco model="r"><compiler angle="radian"/><worldbody>
 <body name="base"><freejoint name="floating_base_joint"/><inertial pos="0 0 0" mass="2.0"/>
  <body name="thigh"><joint name="hip" range="-1.0 1.2"/><inertial pos="0 0 0" mass="1.1"/>
   <body name="hand"><joint name="wrist" range="-0.5000001 0.5"/><inertial pos="0 0 0" mass="0.75"/>
    <body name="toy"><joint name="mjcf_only" type="slide"/><inertial pos="0 0 0" mass="0.2"/></body>
   </body>
  </body>
 </body></worldbody>
 <actuator><position joint="hip" forcerange="-50 50"/><position joint="wrist" forcerange="-5 5"/></actuator>
</mujoco>"""


@pytest.fixture
def report(tmp_path):
    (tmp_path / "r.urdf").write_text(URDF)
    (tmp_path / "r.xml").write_text(MJCF)
    return mc.compare_files(tmp_path / "r.urdf", tmp_path / "r.xml")


def _find(rep, kind, subject):
    return [m for m in rep["mismatches"] if m["kind"] == kind and m["subject"] == subject]


def test_floating_base_matches_freejoint(report):
    assert not [m for m in report["mismatches"] if "floating" in m["subject"]]


def test_joints_in_one_file_only(report):
    assert _find(report, "joint_only_in_urdf", "urdf_only")[0]["urdf"] == "prismatic"
    assert _find(report, "joint_only_in_mjcf", "mjcf_only")[0]["mjcf"] == "prismatic"


def test_limit_and_effort_mismatches(report):
    up = _find(report, "joint_limit_upper", "hip")[0]
    assert (up["urdf"], up["mjcf"], up["size"]) == (1.0, 1.2, "substantive")
    lo = _find(report, "joint_limit_lower", "wrist")[0]
    assert lo["size"] == "rounding"          # listed, but labelled
    eff = _find(report, "joint_effort", "hip")[0]
    assert (eff["urdf"], eff["mjcf"]) == (35.0, 50.0)
    assert not _find(report, "joint_effort", "wrist")


def test_masses_and_fixed_link_merge(report):
    assert _find(report, "link_mass", "thigh")[0]["mjcf"] == 1.1
    assert _find(report, "link_only_in_urdf", "cap")[0]["note"] == "fixed to hand"
    assert _find(report, "body_only_in_mjcf", "toy")
    merge = report["fixed_link_merges"][0]
    assert merge["parent"] == "hand" and merge["merged"] is True   # 0.5 + 0.25
    tot = _find(report, "total_mass", "robot")[0]
    assert tot["urdf"] == pytest.approx(3.85) and tot["mjcf"] == pytest.approx(4.05)


def test_report_shape(report):
    assert report["check"] == "model_literacy"
    assert report["result"] == "MISMATCHES"
    assert report["summary"]["mismatches"] == len(report["mismatches"])
    assert "velocity" in report["not_compared"]["urdf_velocity_limits"]


def test_identical_models_match(tmp_path):
    u = """<robot name="a"><link name="b"><inertial><mass value="1"/></inertial></link></robot>"""
    m = """<mujoco model="a"><worldbody><body name="b"><inertial pos="0 0 0" mass="1"/></body></worldbody></mujoco>"""
    (tmp_path / "a.urdf").write_text(u)
    (tmp_path / "a.xml").write_text(m)
    assert mc.compare_files(tmp_path / "a.urdf", tmp_path / "a.xml")["result"] == "MATCH"


def test_real_g1_files_when_cached():
    entries = ms.cached_entries("unitree-g1")
    if entries is None:
        pytest.skip("G1 model files not cached (robotforge fetch-models)")
    rep = mc.compare_files(entries["urdf"], entries["mjcf"].parent / "g1.xml")
    efforts = {m["subject"]: (m["urdf"], m["mjcf"]) for m in rep["mismatches"]
               if m["kind"] == "joint_effort"}
    assert efforts == {j: (35.0, 50.0) for j in (
        "left_ankle_pitch_joint", "left_ankle_roll_joint",
        "right_ankle_pitch_joint", "right_ankle_roll_joint",
        "waist_pitch_joint", "waist_roll_joint")}
    assert rep["models"]["urdf"]["moving_joints"] == 29
    assert rep["models"]["mjcf"]["moving_joints"] == 29
    assert rep["models"]["urdf"]["total_mass_kg"] == pytest.approx(33.341142, abs=1e-6)
    assert rep["models"]["mjcf"]["total_mass_kg"] == pytest.approx(33.341142, abs=1e-6)


def test_mjcf_degrees_are_converted(tmp_path):
    u = """<robot name="a"><link name="b"/><link name="c"/>
     <joint name="j" type="revolute"><parent link="b"/><child link="c"/>
     <limit lower="-1.5707963268" upper="1.5707963268" effort="1" velocity="1"/></joint></robot>"""
    m = """<mujoco model="a"><worldbody><body name="b"><body name="c">
     <joint name="j" range="-90 90"/></body></body></worldbody></mujoco>"""
    (tmp_path / "a.urdf").write_text(u)
    (tmp_path / "a.xml").write_text(m)
    rep = mc.compare_files(tmp_path / "a.urdf", tmp_path / "a.xml")
    assert not [x for x in rep["mismatches"] if x["kind"].startswith("joint_limit")]
