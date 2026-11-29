"""Read-only RobotForge MCP server (`robotforge mcp`).

What is pinned here:

1. The tools read the owner's robots from every Workshop export shape
   (bare spec, one robot with versions, a list, an account dump) and
   the public Robodex, and say clearly when something is missing.
2. Honesty: a spec that can't be parsed gives NOT_CHECKED with the
   reason, never a pass; Omega1's MEASURE_ME fields stay unknown.
3. Privacy: photos never leave the server.
4. Read-only: every registered tool carries readOnlyHint and no tool
   name suggests a write. (Needs the optional `mcp` package; skipped
   without it.)
"""
import asyncio
import json
from pathlib import Path

import pytest

from robotforge import mcp_tools as t

ROOT = Path(__file__).resolve().parent.parent
BURGER = json.loads((ROOT / "examples" / "turtlebot3-burger.json").read_text())
PHOTO = "data:image/jpeg;base64,AAAA"


def _garage_robot(rid="rover-1", name="My Rover"):
    v1 = dict(BURGER, name="my-rover")
    v2 = dict(v1, mass_kg=1.2)
    return {"id": rid, "name": name, "createdAt": "2026-11-10T00:00:00Z",
            "photo": PHOTO, "photoSet": [PHOTO],
            "versions": [
                {"id": "v1", "label": "Baseline", "source": "upload",
                 "createdAt": "2026-11-10T00:00:00Z", "spec": v1},
                {"id": "v2", "label": "Heavier", "source": "edit",
                 "createdAt": "2026-11-10T01:00:00Z", "spec": v2,
                 "estimatedPaths": ["mass_kg"]}]}


@pytest.fixture
def robots_dir(tmp_path):
    (tmp_path / "rover.json").write_text(json.dumps(_garage_robot()))
    (tmp_path / "burger-copy.json").write_text(json.dumps(BURGER))
    (tmp_path / "account.json").write_text(json.dumps({"data": {
        "rf.garage.v1": [
            _garage_robot("arm-9", "Desk Arm"),
            {"id": "half", "name": "Half Built", "versions": [
                {"id": "a", "label": "Baseline",
                 "spec": {"name": "half", "drivetrain": "skid_steer"}}]},
            dict(_garage_robot("gone", "Archived Bot"),
                 archivedAt="2026-11-01T00:00:00Z")],
        "rf.inventory.v1": [{"part": "lipo_4s_5200", "qty": 1,
                             "photo": PHOTO}]}}))
    (tmp_path / "notes.json").write_text(json.dumps({"hello": "world"}))
    (tmp_path / "broken.json").write_text("{not json")
    return tmp_path


def test_loads_every_export_shape(robots_dir):
    ws = t.Workspace(robots_dir)
    out = t.list_robots(ws)
    names = {r["name"] for r in out["mine"]}
    assert names == {"My Rover", "turtlebot3-burger", "Desk Arm",
                     "Half Built"}
    assert "Archived Bot" not in names
    assert any("notes.json" in p for p in out["load_problems"])
    assert any("broken.json" in p for p in out["load_problems"])
    assert len(out["robodex"]) >= 12


def test_no_folder_serves_robodex_only(monkeypatch):
    monkeypatch.delenv("ROBOTFORGE_ROBOTS_DIR", raising=False)
    ws = t.Workspace()
    out = t.list_robots(ws)
    assert out["mine"] == [] and "mine_status" in out
    with pytest.raises(t.ToolError, match="--robots"):
        t.get_robot(ws, "nothing-called-this")


def test_get_robot_versions_and_no_photos(robots_dir):
    ws = t.Workspace(robots_dir)
    r = t.get_robot(ws, "my rover")
    assert r["source"] == "mine"
    assert r["version"]["label"] == "Heavier"
    assert r["spec"]["mass_kg"] == 1.2
    assert [v["label"] for v in r["versions"]] == ["Baseline", "Heavier"]
    assert t.get_robot(ws, "rover-1", "baseline")["spec"]["mass_kg"] == \
        BURGER["mass_kg"]
    with pytest.raises(t.ToolError, match="Versions: Baseline, Heavier"):
        t.get_robot(ws, "rover-1", "v9")
    assert PHOTO not in json.dumps(t.get_inventory(ws))
    assert PHOTO not in json.dumps(t.strip_photos(_garage_robot()))


def test_checks_pass_fail_and_not_checked(robots_dir):
    ws = t.Workspace(robots_dir)
    ok = t.run_checks(ws, "my rover")
    assert ok["verdict"] in ("PASS", "PASS_WITH_WARNINGS", "FAIL")
    assert ok["estimated_fields"] == ["mass_kg"]
    assert "not_run" in ok["stability"]  # wheeled: no legs
    assert ok["rover"]["kind"] == "estimate"
    half = t.run_checks(ws, "half built")
    assert half["verdict"] == "NOT_CHECKED" and half["reason"]
    assert t.get_twin(ws, "half built")["twin"] is None


def test_robodex_lookups():
    ws = t.Workspace()
    with pytest.raises(t.ToolError, match="ambiguous"):
        t.run_checks(ws, "turtlebot3")
    twin = t.get_twin(ws, "#002", include_urdf=True)
    assert "base_link" in twin["links"] and twin["urdf"].startswith("<")
    ev = t.get_sim_evidence(ws, "andino")
    assert ev["status"] == "FAIL" and ev["runs"]
    assert t.get_sim_evidence(ws, "dex:#007")["robot"] == "Unitree Go2"
    parts = t.get_parts_list(ws, "andino")
    assert {p["part"] for p in parts["parts"]} >= {"motor", "wheel",
                                                   "battery"}
    assert "not included" in parts["prices"]
    electronics = [p["what"] for p in parts["parts"]
                   if p["part"] == "electronics"]
    assert any("L298N" in e for e in electronics)
    assert any("buck" in e for e in electronics)
    assert not any("Battery" in e for e in electronics)
    burger = t.run_checks(ws, "#002")
    if any(c["status"] == "FAIL" for c in burger["rover"]["checks"]):
        assert burger["verdict"] == "FAIL"
    assert t.search_parts(ws, "lipo")["total"] >= 1
    assert t.get_part(ws, "lipo_4s_5200")["part"]["id"] == "lipo_4s_5200"


def test_inventory_only_account_dump(tmp_path):
    (tmp_path / "parts.json").write_text(json.dumps(
        {"rf.inventory.v1": [{"part": "lipo_4s_5200", "qty": 2}]}))
    ws = t.Workspace(tmp_path)
    assert ws.load_problems == []
    assert t.get_inventory(ws)["inventory"][0]["qty"] == 2


def test_mine_has_no_recorded_gate_run(robots_dir):
    ws = t.Workspace(robots_dir)
    assert t.get_sim_evidence(ws, "my rover")["status"] == "NOT_RUN"


def test_omega1_records_keep_unknowns():
    out = t.get_omega1_records(t.Workspace(), "")
    levels = {f.get("evidence") for f in out["fields"].values()}
    assert "DOCUMENTED" in levels
    assert "MEASURE_ME" in out["evidence_levels"]
    assert "Do not fill them in" in out["note"]


def test_server_tools_are_all_read_only(robots_dir):
    pytest.importorskip("mcp")
    from robotforge.mcp_server import build_server
    server = build_server(str(robots_dir))
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert {"list_robots", "get_robot", "run_checks", "get_twin",
            "get_sim_evidence", "get_parts_list", "list_tests",
            "run_motion_test"} <= names
    for tool in tools:
        ann = tool.annotations.model_dump(by_alias=True)
        assert ann["readOnlyHint"] is True
        assert ann["destructiveHint"] is False
        assert not any(w in tool.name for w in
                       ("set", "save", "write", "delete", "apply", "update"))


# ---- "press play": static checks are not proof it moves ----------------

def _fake_run(drive_truth=1.0, drive_odom=1.0, turn_truth=90.0,
              turn_odom=90.0):
    def run(spec, workdir, *, drive_m=1.0, turn_deg=90.0, **_):
        print("progress line that must not reach the MCP stdout channel")
        return {"drive": {"commanded_m": drive_m, "truth_m": drive_truth,
                          "measured_m": drive_odom},
                "turn": {"commanded_deg": turn_deg, "truth_deg": turn_truth,
                         "measured_deg": turn_odom}}
    return run


@pytest.fixture
def fake_gazebo(monkeypatch):
    monkeypatch.setattr(t.shutil, "which", lambda name: "/usr/bin/gz")
    monkeypatch.setattr(t.twin_mod, "gazebo_version", lambda: "8.9.0")
    return monkeypatch


def test_static_checks_say_they_are_not_a_motion_test(robots_dir):
    out = t.run_checks(t.Workspace(robots_dir), "my rover")
    assert out["scope"].startswith("static")
    assert "run_motion_test" in out["motion_test"]


def test_list_tests_describes_static_vs_runs_it(monkeypatch):
    monkeypatch.setattr(t.shutil, "which", lambda name: None)
    out = t.list_tests(t.Workspace())
    by_name = {x["name"]: x for x in out["tests"]}
    assert by_name["engineering"]["kind"] == "static"
    motion = by_name["motion"]
    assert motion["kind"] == "runs it" and motion["tool"] == "run_motion_test"
    assert motion["available_here"] is False
    assert motion["thresholds"]["position_error_pct"]["fail_above"] == 10.0
    assert "has not been run" in out["rule"]
    assert out["gazebo"]["available"] is False


def test_motion_test_without_gazebo_is_not_run(robots_dir, monkeypatch):
    monkeypatch.setattr(t.shutil, "which", lambda name: None)
    out = t.run_motion_test(t.Workspace(robots_dir), "my rover")
    assert out["verdict"] == "NOT_RUN" and "Gazebo" in out["reason"]


def test_motion_test_refuses_what_it_cannot_judge(robots_dir, fake_gazebo):
    ws = t.Workspace(robots_dir)
    assert t.run_motion_test(ws, "half built")["verdict"] == "NOT_RUN"
    go2 = t.run_motion_test(ws, "dex:#007")
    assert go2["verdict"] == "NOT_RUN" and "wheeled" in go2["reason"]
    draft = dict(BURGER, description="Photo draft (all dimensions "
                                     "ESTIMATED): from a photo")
    (robots_dir / "draft.json").write_text(json.dumps(draft))
    out = t.run_motion_test(t.Workspace(robots_dir), "draft")
    assert out["verdict"] == "NOT_RUN" and "ESTIMATED" in out["reason"]
    with pytest.raises(t.ToolError, match="drive_m"):
        t.run_motion_test(ws, "my rover", drive_m=50)
    with pytest.raises(t.ToolError, match="turn_deg"):
        t.run_motion_test(ws, "my rover", turn_deg=0)


def test_motion_test_judges_a_real_run(robots_dir, fake_gazebo, capfd):
    fake_gazebo.setattr(t.twin_mod, "run_motion_check", _fake_run())
    ws = t.Workspace(robots_dir)
    ok = t.run_motion_test(ws, "my rover")
    assert ok["verdict"] == "PASS"
    assert [c["name"] for c in ok["checks"]] == [
        "drive_distance", "turn_heading", "odometry_distance",
        "odometry_heading"]
    assert ok["estimated_fields"] == ["mass_kg"]
    assert ok["provenance"]["gazebo_version"] == "8.9.0"
    assert "not a hardware test" in ok["provenance"]["scope"]
    assert "must not reach" not in capfd.readouterr().out

    # Wheels slip: the robot believes it drove 1 m but only did 0.8 m.
    fake_gazebo.setattr(t.twin_mod, "run_motion_check",
                        _fake_run(drive_truth=0.8, drive_odom=1.0))
    bad = t.run_motion_test(ws, "my rover")
    assert bad["verdict"] == "FAIL"
    assert {c["name"] for c in bad["checks"] if c["verdict"] == "FAIL"} >= \
        {"drive_distance", "odometry_distance"}


def test_motion_test_never_passes_a_run_that_did_not_move(robots_dir,
                                                         fake_gazebo):
    fake_gazebo.setattr(t.twin_mod, "run_motion_check",
                        _fake_run(drive_truth=0.0, turn_truth=0.0))
    out = t.run_motion_test(t.Workspace(robots_dir), "my rover")
    assert out["verdict"] == "NOT_RUN" and "no motion" in out["reason"]

    def broken(*a, **k):
        raise t.twin_mod.TwinError("gz sim exited during startup")
    fake_gazebo.setattr(t.twin_mod, "run_motion_check", broken)
    out = t.run_motion_test(t.Workspace(robots_dir), "my rover")
    assert out["verdict"] == "NOT_RUN" and "startup" in out["reason"]


def test_motion_test_restores_the_physics_plugin_path(robots_dir,
                                                      fake_gazebo):
    fake_gazebo.delenv("GZ_SIM_PHYSICS_ENGINE_PATH", raising=False)

    def run(spec, workdir, **kw):
        t.os.environ["GZ_SIM_PHYSICS_ENGINE_PATH"] = str(workdir / "x")
        return _fake_run()(spec, workdir, **kw)
    fake_gazebo.setattr(t.twin_mod, "run_motion_check", run)
    assert t.run_motion_test(t.Workspace(robots_dir),
                             "my rover")["verdict"] == "PASS"
    assert "GZ_SIM_PHYSICS_ENGINE_PATH" not in t.os.environ
