"""Quadcopter gate suite: five flights in PX4 SITL, judged from the logs.

Each gate is one fresh PX4 SITL process flying the design's generated
SIH airframe (``quad.px4_sih_airframe``), driven over MAVLink, and
judged from that process's own ULog flight log — the simulator's
ground-truth topics (``vehicle_local_position_groundtruth``,
``vehicle_attitude_groundtruth``), not the estimator's. The ULog's
sha256 goes into the run record, so every number on the design card
points at one log file.

Gates and thresholds
--------------------
Thresholds were written down before the first run (2026-12-02) as
PROPOSED. Abel adopted them on 2026-12-03 with three changes taken from
4 runs per gate: hover limits 1.5 m / 1.0 m / 5 deg, takeoff tilt measured
from liftoff (not during spool-up on the ground), RTL delay up to 6 s
(PX4's own COM_BAT_ACT_T grace is 5 s).

takeoff   climb to 10 m: final altitude error, time to 95 %, overshoot,
          largest tilt during the climb.
hover     30 s hold at 10 m, starting 5 s after takeoff ends: largest
          horizontal and vertical excursion from the window mean,
          largest tilt, and the measured hover thrust fraction against
          the design estimate.
mission   4-waypoint 40 m square at 15 m, then return-to-launch: every
          waypoint reached, largest cross-track error from the square,
          landed and disarmed within the time limit, landing distance
          from home.
motor_out at 30 m hover motor 1's output channel is cut (so SIH makes
          no thrust from it) and a MAV_CMD_INJECT_FAILURE "motor 1 off"
          is sent, standing in for the ESC telemetry a real ESC would
          report and SIH lacks. A quadcopter cannot keep flying on three
          motors under stock PX4, so this gate grades *containment*:
          PX4 must flag the failure, and the vehicle must come down
          close to where it failed (no fly-away). Impact speed is
          reported, not graded.
low_battery_rtl  hover 60 m from home at 20 m while the simulated
          battery drains to empty over 90 s. PX4's own estimate of the
          remaining charge (voltage based, load compensated) then sits
          a few percent above zero, below the 7 % critical threshold.
          The harness moves the emergency level (land in place) from 5 %
          to 1 % so the gate grades the critical-level action (return)
          on its own; that change is recorded in the run. PX4 must
          switch to return-to-launch only after the battery is low, and
          land near home. (A first scenario held the simulator at 6 %,
          which PX4 reads as ~13 %, so it never reached critical and
          tested nothing; it was replaced before any threshold moved.)

What a PASS means: the PX4 v1.15 flight stack, configured by the
generated airframe, flew this design's rigid-body parameters through
the gate in PX4's SIH simulator. SIH models the body, motors (first
order), linear thrust, drag and ground contact. It does not model
prop aerodynamics, battery sag, wind or sensor faults beyond PX4's
simulated noise. A PASS is "verified in simulation", never flight
hours.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .quad import (SIH_AIRFRAME_ID, QuadParams, estimate, params_sha256,
                   px4_sih_airframe)

GATES = ("takeoff", "hover", "mission", "motor_out", "low_battery_rtl")

# Adopted by Abel on 2026-12-03 (proposed 2026-12-02 before the first run).
THRESHOLDS = {
    "takeoff": {"target_alt_m": 10.0, "alt_error_max_m": 0.5,
                "time_to_95pct_max_s": 15.0, "overshoot_max_m": 1.0,
                "tilt_max_deg": 10.0},
    "hover": {"alt_m": 10.0, "window_s": 30.0, "settle_s": 5.0,
              "horizontal_max_m": 1.5, "vertical_max_m": 1.0,
              "tilt_max_deg": 5.0, "hover_fraction_rel_err_max": 0.15},
    "mission": {"alt_m": 15.0, "side_m": 40.0, "cross_track_max_m": 2.0,
                "time_limit_s": 240.0, "landing_from_home_max_m": 1.5},
    "motor_out": {"alt_m": 30.0, "detect_max_s": 3.0,
                  "impact_radius_max_m": 30.0},
    "low_battery_rtl": {"alt_m": 20.0, "offset_m": 60.0,
                        "drain_s": 90.0, "floor_pct": 0.0,
                        "emergency_thr": 0.01,
                        "rtl_delay_max_s": 6.0,
                        "landing_from_home_max_m": 2.0,
                        "time_limit_s": 300.0},
}

# Harness-only parameters: no RC in SITL, so manual control is off
# (otherwise the RC-loss failsafe fires before the gate starts).
HARNESS_PARAMS = {"COM_RC_IN_MODE": 4, "NAV_DLL_ACT": 0,
                  "SYS_FAILURE_EN": 1, "COM_DISARM_LAND": 2.0}

NAV_MISSION, NAV_LOITER, NAV_RTL, NAV_TAKEOFF, NAV_LAND = 3, 4, 5, 17, 18
NAV_TERMINATION = 16


# --------------------------------------------------------------- judging

def check(name: str, measured, limit, unit: str, ok: bool | None,
          note: str = "") -> dict:
    """One graded measurement, in the Gazebo gate's check shape.
    ``ok=None`` means measured and reported but not graded."""
    verdict = "INFO" if ok is None else ("PASS" if ok else "FAIL")
    out = {"name": name, "measured": measured, "limit": limit,
           "unit": unit, "verdict": verdict}
    if note:
        out["note"] = note
    return out


def verdict_of(checks: list[dict]) -> str:
    graded = [c for c in checks if c["verdict"] != "INFO"]
    if not graded:
        return "NO_DATA"
    return "PASS" if all(c["verdict"] == "PASS" for c in graded) else "FAIL"


def judge(gate: str, m: dict, est: dict | None = None) -> list[dict]:
    """Turn a gate's metrics into checks. Pure; unit-tested."""
    t = THRESHOLDS[gate]
    if m.get("error"):
        return [check("run", m["error"], None, "", False)]
    if gate == "takeoff":
        return [
            check("final_alt_error", m["final_alt_error_m"],
                  t["alt_error_max_m"], "m",
                  abs(m["final_alt_error_m"]) <= t["alt_error_max_m"]),
            check("time_to_95pct", m["time_to_95pct_s"],
                  t["time_to_95pct_max_s"], "s",
                  m["time_to_95pct_s"] is not None
                  and m["time_to_95pct_s"] <= t["time_to_95pct_max_s"]),
            check("overshoot", m["overshoot_m"], t["overshoot_max_m"], "m",
                  m["overshoot_m"] <= t["overshoot_max_m"]),
            check("tilt_during_climb", m["tilt_max_deg"], t["tilt_max_deg"],
                  "deg", m["tilt_max_deg"] <= t["tilt_max_deg"],
                  "from liftoff (altitude above 0.1 m)"),
        ] + ([check("tilt_on_ground", m["tilt_on_ground_max_deg"], None,
                    "deg", None, "spool-up before liftoff, not graded")]
             if "tilt_on_ground_max_deg" in m else [])
    if gate == "hover":
        out = [
            check("horizontal_excursion", m["horizontal_max_m"],
                  t["horizontal_max_m"], "m",
                  m["horizontal_max_m"] <= t["horizontal_max_m"]),
            check("vertical_excursion", m["vertical_max_m"],
                  t["vertical_max_m"], "m",
                  m["vertical_max_m"] <= t["vertical_max_m"]),
            check("tilt", m["tilt_max_deg"], t["tilt_max_deg"], "deg",
                  m["tilt_max_deg"] <= t["tilt_max_deg"]),
        ]
        if "estimate_horizontal_max_m" in m:
            out += [check("estimate_horizontal_excursion",
                          m["estimate_horizontal_max_m"], None, "m", None,
                          "PX4's own estimate; reported, not graded"),
                    check("estimate_vertical_excursion",
                          m["estimate_vertical_max_m"], None, "m", None,
                          "PX4's own estimate; reported, not graded")]
        if est is not None:
            pred = est["hover_thrust_fraction"]
            rel = abs(m["hover_thrust_fraction"] - pred) / pred
            out.append(check("hover_fraction_vs_estimate", round(rel, 4),
                             t["hover_fraction_rel_err_max"], "rel",
                             rel <= t["hover_fraction_rel_err_max"],
                             f"measured {m['hover_thrust_fraction']:.3f}, "
                             f"estimate {pred:.3f}"))
        return out
    if gate == "mission":
        return [
            check("waypoints_reached", m["waypoints_reached"],
                  m["waypoints_total"], "count",
                  m["waypoints_reached"] == m["waypoints_total"]),
            check("cross_track_max", m["cross_track_max_m"],
                  t["cross_track_max_m"], "m",
                  m["cross_track_max_m"] is not None
                  and m["cross_track_max_m"] <= t["cross_track_max_m"]),
            check("landed_and_disarmed", m["landed_disarmed_s"],
                  t["time_limit_s"], "s",
                  m["landed_disarmed_s"] is not None
                  and m["landed_disarmed_s"] <= t["time_limit_s"]),
            check("landing_from_home", m["landing_from_home_m"],
                  t["landing_from_home_max_m"], "m",
                  m["landing_from_home_m"] is not None
                  and m["landing_from_home_m"]
                  <= t["landing_from_home_max_m"]),
        ]
    if gate == "motor_out":
        return [
            check("failure_flagged", m["detect_s"], t["detect_max_s"], "s",
                  m["detect_s"] is not None
                  and m["detect_s"] <= t["detect_max_s"],
                  m.get("detect_source", "")),
            check("impact_radius", m["impact_radius_m"],
                  t["impact_radius_max_m"], "m",
                  m["impact_radius_m"] is not None
                  and m["impact_radius_m"] <= t["impact_radius_max_m"]),
            check("impact_speed", m["impact_speed_m_s"], None, "m/s", None,
                  "reported, not graded: a quad on three motors falls"),
            check("time_to_ground", m["time_to_ground_s"], None, "s", None),
        ]
    if gate == "low_battery_rtl":
        return [
            check("rtl_not_premature", m["battery_at_rtl_pct"],
                  m["low_threshold_pct"], "%",
                  m["battery_at_rtl_pct"] is not None
                  and m["battery_at_rtl_pct"] <= m["low_threshold_pct"]),
            check("rtl_delay_after_critical", m["rtl_delay_s"],
                  t["rtl_delay_max_s"], "s",
                  m["rtl_delay_s"] is not None
                  and m["rtl_delay_s"] <= t["rtl_delay_max_s"]),
            check("landing_from_home", m["landing_from_home_m"],
                  t["landing_from_home_max_m"], "m",
                  m["landing_from_home_m"] is not None
                  and m["landing_from_home_m"]
                  <= t["landing_from_home_max_m"]),
            check("landed_and_disarmed", m["landed_disarmed_s"],
                  t["time_limit_s"], "s",
                  m["landed_disarmed_s"] is not None
                  and m["landed_disarmed_s"] <= t["time_limit_s"]),
        ]
    raise ValueError(gate)


# ------------------------------------------------------- ULog metrics

def _tilt_deg(q0, q1, q2, q3):
    # angle between body z and world z: cos = 1 - 2(q1^2 + q2^2)
    c = 1 - 2 * (q1 * q1 + q2 * q2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


class Log:
    """Thin wrapper over a ULog: per-topic arrays with times in seconds."""

    def __init__(self, path: Path):
        from pyulog import ULog  # optional dependency: pip install pyulog
        self.path = Path(path)
        self.u = ULog(str(path))
        self.t0 = self.u.start_timestamp

    def topic(self, name: str) -> dict:
        d = self.u.get_dataset(name).data
        out = {k: v.tolist() for k, v in d.items()}
        out["t"] = [(x - self.t0) / 1e6 for x in out["timestamp"]]
        return out

    def param_changes(self, name: str) -> list[tuple[float, float]]:
        return [((int(ts) - self.t0) / 1e6, v)
                for ts, n, v in self.u.changed_parameters if n == name]

    def initial_param(self, name: str):
        return self.u.initial_parameters.get(name)


def _window(times, t_start, t_end):
    return [i for i, t in enumerate(times) if t_start <= t <= t_end]


def _first(times, pred, start=0.0):
    for i, t in enumerate(times):
        if t >= start and pred(i):
            return i
    return None


def nav_intervals(log: Log) -> list[tuple[float, int]]:
    st = log.topic("vehicle_status")
    out = []
    for t, s in zip(st["t"], st["nav_state"]):
        if not out or out[-1][1] != s:
            out.append((t, int(s)))
    return out


def _armed_intervals(log: Log):
    st = log.topic("vehicle_status")
    return list(zip(st["t"], st["arming_state"]))


def _disarm_time_after(log: Log, t_after: float):
    for t, a in _armed_intervals(log):
        if t > t_after and int(a) == 1:      # 1 = STANDBY (disarmed)
            return t
    return None


def metrics_takeoff(log: Log) -> dict:
    target = THRESHOLDS["takeoff"]["target_alt_m"]
    gt = log.topic("vehicle_local_position_groundtruth")
    alt = [-z for z in gt["z"]]
    ground = alt[0]
    rel = [a - ground for a in alt]
    navs = nav_intervals(log)
    t_to = next((t for t, s in navs if s == NAV_TAKEOFF), None)
    t_hold = next((t for t, s in navs if t_to is not None and t > t_to
                   and s == NAV_LOITER), None)
    if t_to is None:
        return {"error": "takeoff never started"}
    i_lift = _first(gt["t"], lambda i: rel[i] > 0.1, t_to)
    i95 = _first(gt["t"], lambda i: rel[i] >= 0.95 * target, t_to)
    end = (t_hold or t_to) + 8.0
    win = _window(gt["t"], t_to, end)
    final = _window(gt["t"], end - 2.0, end)
    att = log.topic("vehicle_attitude_groundtruth")
    t_lift = gt["t"][i_lift] if i_lift is not None else t_to
    t_climb_end = gt["t"][i95] if i95 is not None else end

    def max_tilt(t0, t1):
        return max((_tilt_deg(att["q[0]"][i], att["q[1]"][i],
                              att["q[2]"][i], att["q[3]"][i])
                    for i in _window(att["t"], t0, t1)), default=0.0)
    # Graded tilt starts at liftoff; spool-up on the ground is reported.
    tilt = max_tilt(t_lift, t_climb_end)
    tilt_ground = max_tilt(t_to, t_lift)
    return {
        "t_takeoff_cmd_s": round(t_to, 2),
        "time_to_95pct_s": (round(gt["t"][i95] - gt["t"][i_lift], 2)
                            if i95 is not None and i_lift is not None
                            else None),
        "peak_alt_m": round(max(rel[i] for i in win), 3),
        "overshoot_m": round(max(0.0, max(rel[i] for i in win) - target), 3),
        "final_alt_m": round(sum(rel[i] for i in final) / len(final), 3),
        "final_alt_error_m": round(
            sum(rel[i] for i in final) / len(final) - target, 3),
        "tilt_max_deg": round(tilt, 2),
        "tilt_on_ground_max_deg": round(tilt_ground, 2),
    }


def metrics_hover(log: Log) -> dict:
    t = THRESHOLDS["hover"]
    navs = nav_intervals(log)
    t_to = next((x for x, s in navs if s == NAV_TAKEOFF), None)
    t_hold = next((x for x, s in navs if t_to is not None and x > t_to
                   and s == NAV_LOITER), None)
    if t_hold is None:
        return {"error": "never reached hold after takeoff"}
    a, b = t_hold + t["settle_s"], t_hold + t["settle_s"] + t["window_s"]
    gt = log.topic("vehicle_local_position_groundtruth")
    w = _window(gt["t"], a, b)
    if not w or gt["t"][w[-1]] < b - 1.0:
        return {"error": "hover window not fully logged"}
    xs, ys, zs = ([gt[k][i] for i in w] for k in ("x", "y", "z"))
    mx, my, mz = sum(xs) / len(xs), sum(ys) / len(ys), sum(zs) / len(zs)
    lp = log.topic("vehicle_local_position")
    ew = _window(lp["t"], a, b)
    ex, ey, ez = ([lp[k][i] for i in ew] for k in ("x", "y", "z"))
    emx, emy, emz = sum(ex) / len(ex), sum(ey) / len(ey), sum(ez) / len(ez)
    att = log.topic("vehicle_attitude_groundtruth")
    aw = _window(att["t"], a, b)
    mot = log.topic("actuator_motors")
    mw = _window(mot["t"], a, b)
    thr = [sum(mot[f"control[{k}]"][i] for k in range(4)) / 4 for i in mw]
    return {
        "window_s": [round(a, 2), round(b, 2)],
        "samples": len(w),
        "horizontal_max_m": round(max(math.hypot(x - mx, y - my)
                                      for x, y in zip(xs, ys)), 4),
        "vertical_max_m": round(max(abs(z - mz) for z in zs), 4),
        "mean_alt_m": round(-mz + gt["z"][0], 3),
        "tilt_max_deg": round(max(_tilt_deg(att["q[0]"][i], att["q[1]"][i],
                                            att["q[2]"][i], att["q[3]"][i])
                                  for i in aw), 3),
        "hover_thrust_fraction": round(sum(thr) / len(thr), 4),
        # The same excursions in PX4's own position estimate: how well the
        # controller holds what it believes. The gap to the ground-truth
        # numbers above is the simulated navigation (GNSS/baro) error.
        "estimate_horizontal_max_m": round(max(
            math.hypot(x - emx, y - emy) for x, y in zip(ex, ey)), 4),
        "estimate_vertical_max_m": round(max(abs(z - emz) for z in ez), 4),
    }


def _seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    s = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx
                                               + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + s * dx), py - (ay + s * dy))


def metrics_mission(log: Log, waypoints_ne: list[tuple[float, float]]
                    ) -> dict:
    """``waypoints_ne`` are the square's corners in metres north/east of
    home, in flight order. The graded path starts at home (where the
    takeoff item ends) so the first leg, home to corner 1, counts too."""
    t = THRESHOLDS["mission"]
    mr = log.topic("mission_result")
    reached = sorted({int(s) for s in mr["seq_reached"] if s >= 0})
    # items: 0 takeoff, 1..4 corners, 5 RTL
    corner_seqs = [1, 2, 3, 4]
    n_reached = sum(1 for s in corner_seqs if s in reached)
    t_reach = {}
    for tt, s in zip(mr["t"], mr["seq_reached"]):
        s = int(s)
        if s in [0] + corner_seqs and s not in t_reach:
            t_reach[s] = tt
    gt = log.topic("vehicle_local_position_groundtruth")
    hx, hy = gt["x"][0], gt["y"][0]          # home in the local frame
    xt = None
    if 0 in t_reach and 4 in t_reach:
        w = _window(gt["t"], t_reach[0], t_reach[4])
        poly = [(hx, hy)] + [(hx + n, hy + e) for n, e in waypoints_ne]
        xt = max(min(_seg_dist(gt["x"][i], gt["y"][i], *poly[k], *poly[k + 1])
                     for k in range(len(poly) - 1)) for i in w)
    navs = nav_intervals(log)
    t_start = next((x for x, s in navs if s in (NAV_MISSION, NAV_TAKEOFF)),
                   None)
    t_rtl = next((x for x, s in navs if s == NAV_RTL), None)
    t_disarm = _disarm_time_after(log, t_rtl) if t_rtl else None
    land = None
    if t_disarm is not None:
        i = _first(gt["t"], lambda i: True, t_disarm)
        land = math.hypot(gt["x"][i] - gt["x"][0], gt["y"][i] - gt["y"][0])
    return {
        "waypoints_total": len(corner_seqs),
        "waypoints_reached": n_reached,
        "reach_times_s": {str(k): round(v, 2) for k, v in t_reach.items()
                          if k in corner_seqs},
        "cross_track_max_m": round(xt, 3) if xt is not None else None,
        "landed_disarmed_s": (round(t_disarm - t_start, 2)
                              if t_disarm and t_start is not None else None),
        "landing_from_home_m": round(land, 3) if land is not None else None,
    }


def metrics_motor_out(log: Log) -> dict:
    vc = log.topic("vehicle_command")
    cuts = [t for t, c, p1, p2 in zip(vc["t"], vc["command"], vc["param1"],
                                      vc["param2"])
            if int(c) == MAV_CMD_INJECT_FAILURE and round(p1) == 101
            and round(p2) == 1]
    if not cuts:
        return {"error": "motor failure injection not found in the log"}
    t_cut = cuts[0]
    fd = log.topic("failure_detector_status")
    i_fd = _first(fd["t"], lambda i: fd["fd_motor"][i] or fd["fd_roll"][i]
                  or fd["fd_pitch"][i], t_cut)
    detect = round(fd["t"][i_fd] - t_cut, 3) if i_fd is not None else None
    src = ""
    if i_fd is not None:
        flags = [k for k in ("fd_motor", "fd_roll", "fd_pitch")
                 if fd[k][i_fd]]
        src = "failure_detector_status: " + ", ".join(flags)
    gt = log.topic("vehicle_local_position_groundtruth")
    ground_z = gt["z"][0]
    i0 = _first(gt["t"], lambda i: True, t_cut)
    i_hit = _first(gt["t"], lambda i: gt["z"][i] >= ground_z - 0.15, t_cut)
    out = {"t_cut_s": round(t_cut, 3), "detect_s": detect,
           "detect_source": src, "cut_alt_m": round(ground_z - gt["z"][i0], 2)}
    if i_hit is None:
        out.update(impact_radius_m=None, impact_speed_m_s=None,
                   time_to_ground_s=None)
        return out
    vi = max(0, i_hit - 1)
    out.update(
        impact_radius_m=round(math.hypot(gt["x"][i_hit] - gt["x"][i0],
                                         gt["y"][i_hit] - gt["y"][i0]), 3),
        impact_speed_m_s=round(math.sqrt(gt["vx"][vi] ** 2 + gt["vy"][vi] ** 2
                                         + gt["vz"][vi] ** 2), 2),
        time_to_ground_s=round(gt["t"][i_hit] - t_cut, 2),
        max_horizontal_m=round(max(
            math.hypot(gt["x"][i] - gt["x"][i0], gt["y"][i] - gt["y"][i0])
            for i in range(i0, i_hit + 1)), 3))
    navs = [(round(x, 2), s) for x, s in nav_intervals(log) if x >= t_cut]
    out["nav_states_after_cut"] = navs[:6]
    return out


def metrics_low_battery(log: Log) -> dict:
    bat = log.topic("battery_status")
    crit = float(log.initial_param("BAT_CRIT_THR"))
    low = float(log.initial_param("BAT_LOW_THR"))
    navs = nav_intervals(log)
    t_rtl = next((x for x, s in navs if s == NAV_RTL), None)
    i_crit = _first(bat["t"], lambda i: bat["remaining"][i] <= crit)
    out = {"critical_threshold_pct": round(crit * 100, 1),
           "low_threshold_pct": round(low * 100, 1),
           "t_critical_s": round(bat["t"][i_crit], 2) if i_crit is not None
           else None,
           "t_rtl_s": round(t_rtl, 2) if t_rtl is not None else None}
    if t_rtl is None:
        out.update(battery_at_rtl_pct=None, rtl_delay_s=None,
                   landing_from_home_m=None, landed_disarmed_s=None)
        return out
    i_r = _first(bat["t"], lambda i: True, t_rtl)
    out["battery_at_rtl_pct"] = round(bat["remaining"][i_r or 0] * 100, 1)
    out["rtl_delay_s"] = (round(t_rtl - bat["t"][i_crit], 2)
                          if i_crit is not None else None)
    gt = log.topic("vehicle_local_position_groundtruth")
    t_disarm = _disarm_time_after(log, t_rtl)
    t_arm = next((x for x, a in _armed_intervals(log) if int(a) == 2), None)
    if t_disarm is None:
        out.update(landing_from_home_m=None, landed_disarmed_s=None)
        return out
    i = _first(gt["t"], lambda i: True, t_disarm)
    out["landing_from_home_m"] = round(math.hypot(
        gt["x"][i] - gt["x"][0], gt["y"][i] - gt["y"][0]), 3)
    out["landed_disarmed_s"] = (round(t_disarm - t_arm, 2)
                                if t_arm is not None else None)
    out["max_distance_from_home_m"] = round(max(
        math.hypot(x - gt["x"][0], y - gt["y"][0])
        for x, y in zip(gt["x"], gt["y"])), 2)
    return out


# ------------------------------------------------------------ flying

@dataclass
class Px4:
    """Where PX4 SITL is built (``make px4_sitl_default``)."""
    build_dir: Path

    def __post_init__(self):
        # PX4 runs with cwd set to the run folder, so relative paths would
        # resolve against the wrong directory.
        self.build_dir = Path(self.build_dir).resolve()

    @property
    def binary(self) -> Path:
        return self.build_dir / "bin" / "px4"

    @property
    def etc(self) -> Path:
        return self.build_dir / "etc"

    def version(self) -> str:
        src = self.build_dir.parent.parent
        try:
            return subprocess.run(["git", "-C", str(src), "describe",
                                   "--tags", "--always"], text=True,
                                  capture_output=True).stdout.strip()
        except OSError:
            return "unknown"


    def patch(self) -> dict:
        """The local diff applied to PX4 (expected: the SIH motor-failure
        patch in tools/px4/), recorded by hash so a run says exactly which
        simulator code flew it."""
        src = self.build_dir.parent.parent
        try:
            diff = subprocess.run(["git", "-C", str(src), "diff"], text=True,
                                  capture_output=True).stdout
        except OSError:
            return {"diff_sha256": None}
        return {"diff_sha256": hashlib.sha256(diff.encode()).hexdigest()
                if diff else None,
                "files": sorted({ln[6:] for ln in diff.splitlines()
                                 if ln.startswith("+++ b/")})}


@dataclass
class Flight:
    mav: object
    home_lat: float = 0.0
    home_lon: float = 0.0
    home_alt: float = 0.0
    events: list = field(default_factory=list)
    t0: float = field(default_factory=time.monotonic)

    def log(self, msg: str):
        self.events.append({"t_wall_s": round(time.monotonic() - self.t0, 2),
                            "event": msg})

    def pump(self, seconds: float, until=None):
        """Read MAVLink for up to ``seconds``; stop early when
        ``until(msg)`` is true. Records STATUSTEXT as events."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            m = self.mav.recv_match(blocking=True, timeout=0.2)
            if m is None:
                continue
            if m.get_type() == "STATUSTEXT":
                self.log("px4: " + m.text)
            if until is not None and until(m):
                return m
        return None

    def cmd(self, command: int, *params, wait_ack=True):
        p = list(params) + [0] * (7 - len(params))
        self.mav.mav.command_long_send(self.mav.target_system,
                                       self.mav.target_component,
                                       command, 0, *p)
        if not wait_ack:
            return None
        ack = self.pump(5, lambda m: m.get_type() == "COMMAND_ACK"
                        and m.command == command)
        res = None if ack is None else int(ack.result)
        self.log(f"cmd {command} -> {res}")
        return res

    def set_param(self, name: str, value: float):
        from pymavlink import mavutil
        ptype = (mavutil.mavlink.MAV_PARAM_TYPE_INT32
                 if float(value).is_integer() and name not in FLOAT_PARAMS
                 else mavutil.mavlink.MAV_PARAM_TYPE_REAL32)
        for _ in range(3):
            if ptype == mavutil.mavlink.MAV_PARAM_TYPE_INT32:
                import struct
                v = struct.unpack("f", struct.pack("i", int(value)))[0]
            else:
                v = float(value)
            self.mav.mav.param_set_send(self.mav.target_system,
                                        self.mav.target_component,
                                        name.encode(), v, ptype)
            got = self.pump(3, lambda m: m.get_type() == "PARAM_VALUE"
                            and m.param_id == name)
            if got is not None:
                self.log(f"param {name} = {value}")
                return
        raise RuntimeError(f"param {name} not acknowledged")

    def nav_state_wait(self, sub_modes: set, seconds: float):
        def is_mode(m):
            if m.get_type() != "HEARTBEAT" or m.get_srcComponent() != 1:
                return False
            main = (m.custom_mode >> 16) & 0xFF
            sub = (m.custom_mode >> 24) & 0xFF
            return main == 4 and sub in sub_modes
        return self.pump(seconds, is_mode)

    def wait_disarmed(self, seconds: float):
        return self.pump(seconds, lambda m: m.get_type() == "HEARTBEAT"
                         and m.get_srcComponent() == 1
                         and not (m.base_mode & 128))

    def ne_to_latlon(self, north: float, east: float):
        lat = self.home_lat + math.degrees(north / 6378137.0)
        lon = self.home_lon + math.degrees(
            east / (6378137.0 * math.cos(math.radians(self.home_lat))))
        return lat, lon


FLOAT_PARAMS = {"MIS_TAKEOFF_ALT", "SIM_BAT_DRAIN", "SIM_BAT_MIN_PCT",
                "COM_DISARM_LAND", "BAT_CRIT_THR", "BAT_LOW_THR", "BAT_EMERGEN_THR",
                "RTL_RETURN_ALT", "RTL_DESCEND_ALT"}

SUB_TAKEOFF, SUB_LOITER, SUB_MISSION, SUB_RTL, SUB_LAND = 2, 3, 4, 5, 6
MAV_CMD_NAV_TAKEOFF, MAV_CMD_NAV_LAND, MAV_CMD_ARM = 22, 21, 400
MAV_CMD_DO_REPOSITION, MAV_CMD_MISSION_START = 192, 300
MAV_CMD_INJECT_FAILURE = 420


def _connect(port: int, timeout: float = 60.0) -> Flight:
    from pymavlink import mavutil
    mav = mavutil.mavlink_connection(f"udpin:127.0.0.1:{port}",
                                     source_system=245)
    hb = mav.wait_heartbeat(timeout=timeout)
    if hb is None:
        raise RuntimeError("no heartbeat from PX4")
    f = Flight(mav)
    # Wait for a home position (GPS + EKF ready).
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        f.cmd(512, 242, wait_ack=False)   # MAV_CMD_REQUEST_MESSAGE HOME
        m = f.pump(1.0, lambda m: m.get_type() == "HOME_POSITION")
        if m is not None:
            f.home_lat, f.home_lon = m.latitude / 1e7, m.longitude / 1e7
            f.home_alt = m.altitude / 1000.0
            f.log("home position received")
            break
    else:
        raise RuntimeError("no home position")
    return f


def _takeoff(f: Flight, alt: float):
    f.set_param("MIS_TAKEOFF_ALT", alt)
    for attempt in range(20):
        if f.cmd(MAV_CMD_ARM, 1) == 0:
            break
        f.pump(2)
    else:
        raise RuntimeError("PX4 refused to arm")
    if f.cmd(MAV_CMD_NAV_TAKEOFF, 0, 0, 0, float("nan"), float("nan"),
             float("nan"), float("nan")) != 0:
        raise RuntimeError("takeoff refused")
    if f.nav_state_wait({SUB_TAKEOFF}, 10) is None:
        raise RuntimeError("never entered takeoff")
    if f.nav_state_wait({SUB_LOITER}, 60) is None:
        raise RuntimeError("takeoff did not finish")
    f.log("takeoff finished, holding")


def _land(f: Flight, seconds: float = 90):
    f.cmd(MAV_CMD_NAV_LAND, 0, 0, 0, float("nan"), float("nan"),
          float("nan"), float("nan"))
    f.wait_disarmed(seconds)


def fly_takeoff(f: Flight, ctx: dict):
    _takeoff(f, THRESHOLDS["takeoff"]["target_alt_m"])
    f.pump(10)
    _land(f)


def fly_hover(f: Flight, ctx: dict):
    t = THRESHOLDS["hover"]
    _takeoff(f, t["alt_m"])
    f.pump(t["settle_s"] + t["window_s"] + 2)
    _land(f)


def mission_square(side: float) -> list[tuple[float, float]]:
    return [(side, 0.0), (side, side), (0.0, side), (0.0, 0.0)]


def fly_mission(f: Flight, ctx: dict):
    from pymavlink import mavutil
    t = THRESHOLDS["mission"]
    ml = mavutil.mavlink
    items = [(ml.MAV_CMD_NAV_TAKEOFF, 0.0, 0.0, t["alt_m"])]
    for n, e in mission_square(t["side_m"]):
        items.append((ml.MAV_CMD_NAV_WAYPOINT, n, e, t["alt_m"]))
    items.append((ml.MAV_CMD_NAV_RETURN_TO_LAUNCH, 0.0, 0.0, 0.0))
    ctx["mission_items"] = [{"seq": i, "command": c, "north_m": n,
                             "east_m": e, "alt_m": a}
                            for i, (c, n, e, a) in enumerate(items)]
    mav = f.mav
    mav.mav.mission_count_send(mav.target_system, mav.target_component,
                               len(items), 0)
    sent = set()
    while True:
        m = f.pump(5, lambda m: m.get_type() in (
            "MISSION_REQUEST_INT", "MISSION_REQUEST", "MISSION_ACK"))
        if m is None:
            raise RuntimeError("mission upload stalled")
        if m.get_type() == "MISSION_ACK":
            if m.type != 0:
                raise RuntimeError(f"mission rejected ({m.type})")
            break
        c, n, e, a = items[m.seq]
        if c == ml.MAV_CMD_NAV_RETURN_TO_LAUNCH:
            frame, x, y = ml.MAV_FRAME_MISSION, 0, 0
        else:
            lat, lon = f.ne_to_latlon(n, e)
            frame, x, y = (ml.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
                           int(lat * 1e7), int(lon * 1e7))
        hold_acc = 0.0 if c == ml.MAV_CMD_NAV_RETURN_TO_LAUNCH else 2.0
        mav.mav.mission_item_int_send(
            mav.target_system, mav.target_component, m.seq, frame, c,
            1 if m.seq == 0 else 0, 1, 0, hold_acc, 0, float("nan"), x, y,
            a if frame != ml.MAV_FRAME_MISSION else 0, 0)
        sent.add(m.seq)
    f.log(f"mission uploaded ({len(items)} items)")
    for _ in range(20):
        if f.cmd(MAV_CMD_ARM, 1) == 0:
            break
        f.pump(2)
    f.cmd(MAV_CMD_MISSION_START, 0, 0)
    if f.wait_disarmed(t["time_limit_s"] + 30) is None:
        f.log("time limit: still armed")
    else:
        f.log("mission flight ended (disarmed)")


def fly_motor_out(f: Flight, ctx: dict):
    t = THRESHOLDS["motor_out"]
    _takeoff(f, t["alt_m"])
    f.pump(5)
    f.log("injecting motor 1 failure")
    # FAILURE_UNIT_SYSTEM_MOTOR=101, FAILURE_TYPE_OFF=1, motor instance 1.
    # SIH zeroes that motor's thrust (tools/px4/sih-motor-failure.patch).
    f.cmd(MAV_CMD_INJECT_FAILURE, 101, 1, 1)
    f.pump(25)
    f.cmd(MAV_CMD_ARM, 0, 21196)          # force disarm after impact
    f.pump(2)


def fly_low_battery(f: Flight, ctx: dict):
    t = THRESHOLDS["low_battery_rtl"]
    f.set_param("SIM_BAT_DRAIN", t["drain_s"])
    f.set_param("SIM_BAT_MIN_PCT", t["floor_pct"])
    # Harness change, recorded in the run: the emergency level (default
    # 5 %, land in place) is moved to 1 % so the gate grades the
    # critical-level action (7 %, return) on its own.
    f.set_param("BAT_EMERGEN_THR", t["emergency_thr"])
    _takeoff(f, t["alt_m"])
    lat, lon = f.ne_to_latlon(t["offset_m"], 0.0)
    f.cmd(MAV_CMD_DO_REPOSITION, -1, 1, 0, float("nan"), lat, lon,
          f.home_alt + t["alt_m"])
    f.log("repositioning away from home; waiting for low battery")
    if f.wait_disarmed(t["time_limit_s"]) is None:
        f.log("time limit: still armed")
    else:
        f.log("flight ended (disarmed)")


FLY = {"takeoff": fly_takeoff, "hover": fly_hover, "mission": fly_mission,
       "motor_out": fly_motor_out, "low_battery_rtl": fly_low_battery}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_gate(gate: str, p: QuadParams, px4: Px4, runs_dir: Path,
             speed: float = 1.0) -> dict:
    """Fly one gate in a fresh PX4 SITL process; return its run record."""
    from pymavlink import mavutil  # noqa: F401 (fail early if missing)
    est = estimate(p)
    airframe = px4_sih_airframe(p, est)
    started = datetime.now(timezone.utc)
    run_id = (f"{p.slug}-{gate}-{started:%Y%m%dT%H%M%SZ}-"
              f"{params_sha256(p)[:6]}")
    work = Path(runs_dir).resolve() / run_id
    work.mkdir(parents=True)
    af_name = f"{SIH_AIRFRAME_ID}_rf_{p.slug}_sih"
    (work / af_name).write_text(airframe)
    installed = px4.etc / "init.d-posix" / "airframes" / af_name
    shutil.copyfile(work / af_name, installed)
    env = dict(os.environ, PX4_SYS_AUTOSTART=str(SIH_AIRFRAME_ID),
               PX4_SIM_SPEED_FACTOR=str(speed), HEADLESS="1")
    root = work / "px4"
    root.mkdir()
    logf = open(work / "px4-console.log", "w")
    proc = subprocess.Popen([str(px4.binary), "-d", "-w", str(root),
                             str(px4.etc)], cwd=root, env=env,
                            stdout=logf, stderr=subprocess.STDOUT)
    ctx: dict = {}
    error = None
    f = None
    try:
        f = _connect(14540)
        for k, v in HARNESS_PARAMS.items():
            f.set_param(k, v)
        f.pump(2)
        FLY[gate](f, ctx)
    except Exception as e:  # recorded, never hidden
        error = f"{type(e).__name__}: {e}"
        if f is not None:
            f.log(f"flight error: {error}")
    finally:
        time.sleep(1.5)
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        logf.close()
    ulogs = sorted(root.glob("log/*/*.ulg"))
    record = {
        "run_id": run_id, "gate": gate, "design": p.name,
        "params_sha256": params_sha256(p),
        "started_utc": started.isoformat(timespec="seconds"),
        "provenance": {
            "simulator": "PX4 SITL with SIH (built-in rigid-body simulator)",
            "px4_version": px4.version(),
            "px4_patch": px4.patch(),
            "sim_speed_factor": speed,
            "airframe_file": af_name,
            "airframe_sha256": hashlib.sha256(airframe.encode()).hexdigest(),
            "harness_params": HARNESS_PARAMS,
            "thresholds": THRESHOLDS[gate],
            "thresholds_status": "ADOPTED by Abel 2026-12-03 (proposed "
                                 "2026-12-02 before the first run)",
        },
        "flight_events": f.events if f else [],
        "context": ctx,
    }
    if ulogs:
        ul = ulogs[-1]
        record["ulog"] = {"file": str(ul.relative_to(work)),
                          "sha256": _sha256(ul),
                          "bytes": ul.stat().st_size}
    if error:
        metrics = {"error": error}
    elif not ulogs:
        metrics = {"error": "PX4 wrote no ULog"}
    else:
        metrics = gate_metrics(gate, ulogs[-1])
    checks = judge(gate, metrics, est)
    record.update(metrics=metrics, checks=checks, verdict=verdict_of(checks))
    (work / "run.json").write_text(json.dumps(record, indent=2) + "\n")
    return record


def gate_metrics(gate: str, ulog_path: Path) -> dict:
    try:
        log = Log(ulog_path)
        return {
            "takeoff": lambda: metrics_takeoff(log),
            "hover": lambda: metrics_hover(log),
            "mission": lambda: metrics_mission(
                log, mission_square(THRESHOLDS["mission"]["side_m"])),
            "motor_out": lambda: metrics_motor_out(log),
            "low_battery_rtl": lambda: metrics_low_battery(log),
        }[gate]()
    except Exception as e:
        return {"error": f"metrics: {type(e).__name__}: {e}"}


def rejudge(run_dir: Path, p: QuadParams) -> dict:
    """Recompute a saved run's metrics and verdict from its own ULog
    (after a metrics fix). The flight is not re-flown; the ULog hash is
    re-checked so the record still points at the same log."""
    run_dir = Path(run_dir)
    rec = json.loads((run_dir / "run.json").read_text())
    ul = run_dir / rec["ulog"]["file"]
    if _sha256(ul) != rec["ulog"]["sha256"]:
        raise RuntimeError("ULog changed since the run")
    if rec["params_sha256"] != params_sha256(p):
        raise RuntimeError("params changed since the run")
    flight_error = next((e["event"] for e in rec.get("flight_events", [])
                         if e["event"].startswith("flight error")), None)
    metrics = ({"error": flight_error} if flight_error
               else gate_metrics(rec["gate"], ul))
    checks = judge(rec["gate"], metrics, estimate(p))
    rec.update(metrics=metrics, checks=checks, verdict=verdict_of(checks),
               rejudged_utc=datetime.now(timezone.utc).isoformat(
                   timespec="seconds"))
    (run_dir / "run.json").write_text(json.dumps(rec, indent=2) + "\n")
    return rec


def run_suite(p: QuadParams, px4: Px4, runs_dir: Path, gates=GATES,
              speed: float = 1.0) -> dict:
    results = [run_gate(g, p, px4, runs_dir, speed) for g in gates]
    return {"design": p.name, "params_sha256": params_sha256(p),
            "gates": {r["gate"]: {"run_id": r["run_id"],
                                  "verdict": r["verdict"]} for r in results},
            "verdict": ("PASS" if all(r["verdict"] == "PASS"
                                      for r in results) else "FAIL"),
            "runs": results}
