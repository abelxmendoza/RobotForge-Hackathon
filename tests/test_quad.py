"""Parametric quadcopter: estimates, generated files, gate judging, card
tracing. No PX4 needed; the flights themselves run with `robotforge quad
gate` on a machine with PX4 SITL built."""
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from robotforge.quad import (QuadError, estimate, gazebo_model, load_params,
                             params_sha256, px4_gz_airframe, px4_sih_airframe,
                             write_design)
from robotforge.quad_card import LABEL_PASS, build_card
from robotforge.quad_gate import GATES, THRESHOLDS, judge, verdict_of

ROOT = Path(__file__).resolve().parents[1]
PARAMS = ROOT / "catalog" / "air" / "rf-q450.json"


@pytest.fixture
def q():
    return load_params(PARAMS)


def test_estimate_physics(q):
    e = estimate(q)
    # mass = frame + 4 motors + 4 props + battery + avionics
    assert e["all_up_mass_kg"] == pytest.approx(
        (300 + 4 * 56 + 4 * 12 + 520 + 150) / 1000)
    assert e["thrust_to_weight"] == pytest.approx(
        4 * e["max_thrust_per_motor_n"] / e["weight_n"], abs=0.01)
    assert e["hover_thrust_fraction"] == pytest.approx(
        1 / e["thrust_to_weight"], abs=0.01)
    # thrust is the smaller of the rpm and power limits
    assert e["max_thrust_per_motor_n"] == pytest.approx(
        min(e["thrust_rpm_limited_n"], e["thrust_power_limited_n"]), abs=1e-3)
    # endurance = usable Wh / hover W
    assert e["endurance_min"] == pytest.approx(
        e["usable_energy_wh"] / e["hover_power_w"] * 60, abs=0.2)
    # Gazebo motor model reproduces max thrust at max rotor speed
    assert e["motor_constant"] * e["omega_max_rad_s"] ** 2 == pytest.approx(
        e["max_thrust_per_motor_n"], rel=1e-3)
    assert e["findings"] == []


def test_heavier_battery_lowers_thrust_to_weight(q):
    heavy = dict(q.raw, battery=dict(q.raw["battery"], mass_g=2500))
    assert estimate(load_params(heavy))["thrust_to_weight"] < \
        estimate(q)["thrust_to_weight"]


def test_underpowered_design_is_flagged(q):
    weak = dict(q.raw, motors=dict(q.raw["motors"], max_power_w=20))
    levels = {f["level"] for f in estimate(load_params(weak))["findings"]}
    assert "ERROR" in levels


def test_overlapping_props_flagged(q):
    big = dict(q.raw, props=dict(q.raw["props"], diameter_in=14))
    checks = {f["check"] for f in estimate(load_params(big))["findings"]}
    assert "prop_clearance" in checks


def test_bad_params_rejected(q):
    with pytest.raises(QuadError):
        load_params({**q.raw, "frame": {"diagonal_mm": -1, "mass_g": 1}})
    with pytest.raises(QuadError):
        load_params({**q.raw, "motors": {**q.raw["motors"], "count": 6}})


def _params(text):
    return dict(ln.split()[2:4] for ln in text.splitlines()
                if ln.startswith("param set"))


def test_sih_airframe_carries_the_design(q):
    e = estimate(q)
    pr = _params(px4_sih_airframe(q, e))
    assert float(pr["SIH_MASS"]) == pytest.approx(e["all_up_mass_kg"])
    assert float(pr["SIH_T_MAX"]) == pytest.approx(
        e["max_thrust_per_motor_n"], abs=1e-3)
    assert float(pr["MPC_THR_HOVER"]) == pytest.approx(
        e["hover_thrust_fraction"], abs=1e-3)
    assert pr["COM_LOW_BAT_ACT"] == "3"
    # quad X: rotors 0/1 spin one way, 2/3 the other
    assert float(pr["CA_ROTOR0_KM"]) > 0 > float(pr["CA_ROTOR2_KM"])
    assert abs(float(pr["CA_ROTOR0_PX"])) == pytest.approx(
        e["motor_offset_xy_m"], abs=1e-4)


def test_gazebo_files(q):
    e = estimate(q)
    sdf, cfg = gazebo_model(q, e)
    root = ET.fromstring(sdf)
    model = root.find("model")
    motors = model.findall("plugin[@name='gz::sim::systems::"
                           "MulticopterMotorModel']")
    assert len(motors) == 4
    assert {m.findtext("turningDirection") for m in motors} == {"cw", "ccw"}
    total = sum(float(l.findtext("inertial/mass"))
                for l in model.findall("link"))
    assert total == pytest.approx(e["all_up_mass_kg"], abs=1e-3)
    assert ET.fromstring(cfg).findtext("sdf") == "model.sdf"
    pr = _params(px4_gz_airframe(q, e))
    assert pr["SIM_GZ_EC_MAX1"] == str(int(round(e["omega_max_rad_s"])))


def test_write_design(q, tmp_path):
    est = write_design(q, tmp_path)
    for f in est["files"]:
        assert (tmp_path / f).is_file()
    assert json.loads((tmp_path / "estimate.json").read_text())[
        "params_sha256"] == params_sha256(q)


# ------------------------------------------------------------- judging

GOOD = {
    "takeoff": {"final_alt_error_m": 0.2, "time_to_95pct_s": 6.0,
                "overshoot_m": 0.4, "tilt_max_deg": 3.0},
    "hover": {"horizontal_max_m": 0.3, "vertical_max_m": 0.2,
              "tilt_max_deg": 2.0, "hover_thrust_fraction": 0.31},
    "mission": {"waypoints_reached": 4, "waypoints_total": 4,
                "cross_track_max_m": 1.0, "landed_disarmed_s": 120.0,
                "landing_from_home_m": 0.5},
    "motor_out": {"detect_s": 0.8, "impact_radius_m": 6.0,
                  "impact_speed_m_s": 14.0, "time_to_ground_s": 3.0},
    "low_battery_rtl": {"battery_at_rtl_pct": 6.5, "low_threshold_pct": 15,
                        "rtl_delay_s": 0.5, "landing_from_home_m": 0.6,
                        "landed_disarmed_s": 150.0},
}


@pytest.mark.parametrize("gate", GATES)
def test_good_metrics_pass(gate, q):
    assert verdict_of(judge(gate, GOOD[gate], estimate(q))) == "PASS"


@pytest.mark.parametrize("gate,key,bad", [
    ("takeoff", "overshoot_m", 2.0),
    ("hover", "horizontal_max_m", 1.9),
    ("hover", "vertical_max_m", 1.2),
    ("takeoff", "tilt_max_deg", 12.0),
    ("low_battery_rtl", "rtl_delay_s", 6.5),
    ("hover", "hover_thrust_fraction", 0.45),
    ("mission", "waypoints_reached", 3),
    ("mission", "cross_track_max_m", None),
    ("motor_out", "detect_s", None),
    ("motor_out", "impact_radius_m", 80.0),
    ("low_battery_rtl", "battery_at_rtl_pct", 40.0),
    ("low_battery_rtl", "rtl_delay_s", None),
])
def test_bad_metric_fails(gate, key, bad, q):
    m = dict(GOOD[gate], **{key: bad})
    assert verdict_of(judge(gate, m, estimate(q))) == "FAIL"


def test_run_error_fails():
    assert verdict_of(judge("hover", {"error": "PX4 refused to arm"})) == \
        "FAIL"


def test_info_checks_do_not_decide():
    checks = judge("motor_out", dict(GOOD["motor_out"],
                                     impact_speed_m_s=99.0))
    assert verdict_of(checks) == "PASS"


def test_thresholds_cover_every_gate():
    assert set(THRESHOLDS) == set(GATES)


# ---------------------------------------------------------------- card

def _run(q, gate, metrics, n=0):
    checks = judge(gate, metrics, estimate(q))
    return {"run_id": f"q450-{gate}-{n}", "gate": gate,
            "params_sha256": params_sha256(q), "started_utc": f"2026-12-02T0{n}",
            "provenance": {"simulator": "PX4 SITL with SIH",
                           "px4_version": "v1.15.4"},
            "ulog": {"sha256": "ab" * 32}, "metrics": metrics,
            "checks": checks, "verdict": verdict_of(checks)}


def test_card_all_pass_is_verified(q):
    card = build_card(q, [_run(q, g, GOOD[g]) for g in GATES])
    assert card["label"] == LABEL_PASS and card["verified_in_simulation"]
    for n in card["numbers"]:
        if n["status"] == "MEASURED":
            assert n["trace"]["run_id"] and n["trace"]["ulog_sha256"]
            assert n["value"] is not None
        else:
            assert n["status"] in ("INPUT", "UNTRACED")
    # power and endurance can never be MEASURED in SIH
    end = next(n for n in card["numbers"] if n["name"].startswith("Endur"))
    assert end["status"] == "UNTRACED" and "reason" in end


def test_card_with_a_failed_gate_is_not_verified(q):
    runs = [_run(q, g, GOOD[g]) for g in GATES]
    runs[1] = _run(q, "hover", dict(GOOD["hover"], horizontal_max_m=1.9))
    card = build_card(q, runs)
    assert not card["verified_in_simulation"]
    assert "hover" in card["label"] and "Verified" not in card["label"]


def test_card_ignores_runs_of_other_params(q):
    other = load_params(dict(q.raw, payload_g=200))
    runs = [_run(q, g, GOOD[g]) for g in GATES]
    stale = _run(other, "hover", GOOD["hover"])
    stale["run_id"] = "stale"
    card = build_card(q, runs + [stale])
    assert card["ignored_runs_params_changed"] == ["stale"]
    assert card["verified_in_simulation"]


def test_card_missing_gate_is_not_run(q):
    card = build_card(q, [_run(q, g, GOOD[g]) for g in GATES[:4]])
    assert card["gates"][-1]["verdict"] == "NOT_RUN"
    assert not card["verified_in_simulation"]
    rtl = [n for n in card["numbers"] if n["name"].startswith("Low battery")]
    assert all(n["status"] == "UNTRACED" for n in rtl)


def test_hover_math_is_finite(q):
    e = estimate(q)
    assert all(math.isfinite(v) for v in e["inertia_kg_m2"].values())


def test_load_runs_accepts_single_run_folder(q, tmp_path):
    from robotforge.quad_card import load_runs
    for g in GATES:
        d = tmp_path / g
        d.mkdir()
        (d / "run.json").write_text(json.dumps(_run(q, g, GOOD[g])))
    one = load_runs([tmp_path / "hover"])
    assert [r["gate"] for r in one] == ["hover"]
    assert len(load_runs([tmp_path])) == 5


def test_px4_paths_are_absolute(tmp_path, monkeypatch):
    from robotforge.quad_gate import Px4
    monkeypatch.chdir(tmp_path)
    assert Px4(Path("build/px4_sitl_default")).binary.is_absolute()


class _FakeLog:
    """Minimal stand-in for a ULog: a straight first leg that wanders."""
    def __init__(self, first_leg_offset):
        t, x, y = [], [], []
        for i in range(41):                     # home -> corner 1 (north)
            t.append(10 + i * 0.5)
            x.append(float(i))
            y.append(first_leg_offset if 5 < i < 35 else 0.0)
        for (n, e) in [(40, 40), (0, 40), (0, 0)]:
            t.append(t[-1] + 10)
            x.append(float(n))
            y.append(float(e))
        self._gt = {"t": t, "x": x, "y": y, "z": [0.0] * len(t)}
        self._mr = {"t": [10, t[40], t[41], t[42], t[43]],
                    "seq_reached": [0, 1, 2, 3, 4]}

    def topic(self, name):
        return {"mission_result": self._mr,
                "vehicle_local_position_groundtruth": self._gt}[name]


def test_mission_cross_track_includes_first_leg(monkeypatch):
    from robotforge import quad_gate
    monkeypatch.setattr(quad_gate, "nav_intervals", lambda log: [])
    sq = quad_gate.mission_square(40.0)
    assert quad_gate.metrics_mission(_FakeLog(0.0), sq)[
        "cross_track_max_m"] == pytest.approx(0.0)
    assert quad_gate.metrics_mission(_FakeLog(20.0), sq)[
        "cross_track_max_m"] == pytest.approx(20.0)


def test_adopted_limits():
    # Adopted by Abel 2026-12-03 from 4 runs per gate.
    assert THRESHOLDS["hover"]["horizontal_max_m"] == 1.5
    assert THRESHOLDS["hover"]["vertical_max_m"] == 1.0
    assert THRESHOLDS["hover"]["tilt_max_deg"] == 5.0
    assert THRESHOLDS["low_battery_rtl"]["rtl_delay_max_s"] == 6.0


def test_ground_tilt_is_reported_not_graded():
    m = dict(GOOD["takeoff"], tilt_on_ground_max_deg=12.2)
    checks = judge("takeoff", m)
    ground = next(c for c in checks if c["name"] == "tilt_on_ground")
    assert ground["verdict"] == "INFO"
    assert verdict_of(checks) == "PASS"
