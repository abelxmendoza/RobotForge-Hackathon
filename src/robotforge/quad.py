"""Parametric quadcopter designer (Air Vehicles Plan, Phase 1).

Parameters in (frame size, motors, props, battery) -> design estimates
out (thrust-to-weight, hover thrust fraction, hover power, endurance),
plus two simulator inputs generated from the same numbers:

- a PX4 SITL airframe for **SIH** (PX4's built-in rigid-body simulator,
  which needs no Gazebo) — this is what the gate suite flies;
- a PX4 SITL airframe for **Gazebo** plus a Gazebo Sim model
  (``model.sdf`` / ``model.config``) in the shape of PX4's own x500.

Every number this module returns is a *design estimate*: first-order
physics (momentum theory, a static thrust coefficient, a lumped
efficiency). None of it is a measurement. The design card only calls a
number "verified in simulation" when a gate run measured it; see
``quad_card.py``.

Physics used
------------
Static thrust per motor is the smaller of two limits:

- rpm-limited:   T = C_T * rho * n^2 * D^4, with n = KV * V_nom * k_load / 60
- power-limited: T = (P_shaft * FM * sqrt(2 * rho * A))^(2/3)
  (ideal momentum theory, P_shaft = motor max electrical power * eta)

Hover power per motor is momentum theory, T_h^1.5 / sqrt(2 rho A),
divided by the figure of merit and the motor+ESC efficiency. Endurance
is usable battery energy over hover power. Rotor drag torque uses
Q/T = (C_Q / C_T) * D.
"""
from __future__ import annotations

import hashlib
import json
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

G = 9.80665
RHO = 1.225          # sea-level ISA air density, kg/m^3
CELL_V_NOM = 3.7     # LiPo nominal volts per cell
INCH = 0.0254

# Pre-sim design checks. A design that fails one is still generated (so
# the gate can show what happens), but the card leads with the finding.
TW_MIN_ERROR = 1.5   # below this the vehicle has almost no control margin
TW_MIN_WARN = 2.0    # PX4 docs/common practice: aim for >= 2:1
HOVER_FRACTION_MAX = 0.6

SIH_AIRFRAME_ID = 22100   # unused range in PX4 v1.15 init.d-posix
GZ_AIRFRAME_ID = 22101


class QuadError(ValueError):
    pass


@dataclass(frozen=True)
class QuadParams:
    raw: dict

    @property
    def name(self) -> str:
        return self.raw["name"]

    @property
    def slug(self) -> str:
        return self.raw.get("slug") or "".join(
            c if c.isalnum() else "_" for c in self.name.lower()).strip("_")


REQUIRED = {
    "frame": ["diagonal_mm", "mass_g"],
    "motors": ["kv", "mass_g", "max_power_w"],
    "props": ["diameter_in", "pitch_in", "mass_g"],
    "battery": ["cells", "capacity_mah", "mass_g"],
}

DEFAULTS = {
    "props": {"ct": 0.11, "cq": 0.0072},
    "battery": {"usable_fraction": 0.8},
    "efficiency": {"figure_of_merit": 0.6, "motor_esc": 0.75,
                   "rpm_load_factor": 0.75},
    "avionics_g": 0.0,
    "payload_g": 0.0,
    "motor_time_constant_s": 0.05,
}


def load_params(path_or_dict) -> QuadParams:
    raw = (json.loads(Path(path_or_dict).read_text())
           if not isinstance(path_or_dict, dict) else dict(path_or_dict))
    if not raw.get("name"):
        raise QuadError("params need a 'name'")
    for block, keys in REQUIRED.items():
        if block not in raw:
            raise QuadError(f"params missing block '{block}'")
        for k in keys:
            v = raw[block].get(k)
            if not isinstance(v, (int, float)) or v <= 0:
                raise QuadError(f"{block}.{k} must be a positive number")
    for block, vals in DEFAULTS.items():
        if isinstance(vals, dict):
            raw[block] = {**vals, **raw.get(block, {})}
        else:
            raw.setdefault(block, vals)
    if raw["motors"].get("count", 4) != 4:
        raise QuadError("Phase 1 designs quadcopters only (motors.count = 4)")
    return QuadParams(raw)


def params_sha256(p: QuadParams) -> str:
    blob = json.dumps(p.raw, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def _r(x: float, n: int = 3) -> float:
    return float(round(x, n))


def estimate(p: QuadParams) -> dict:
    """Design estimates. Pure arithmetic over the params; no simulator."""
    r = p.raw
    fr, mo, pr, ba, ef = (r["frame"], r["motors"], r["props"], r["battery"],
                          r["efficiency"])
    v_nom = ba["cells"] * CELL_V_NOM
    d = pr["diameter_in"] * INCH
    area = math.pi * (d / 2) ** 2

    mass_g = (fr["mass_g"] + 4 * mo["mass_g"] + 4 * pr["mass_g"]
              + ba["mass_g"] + r["avionics_g"] + r["payload_g"])
    m = mass_g / 1000.0
    weight_n = m * G

    n_max = mo["kv"] * v_nom * ef["rpm_load_factor"] / 60.0     # rev/s
    t_rpm = pr["ct"] * RHO * n_max ** 2 * d ** 4
    p_shaft = mo["max_power_w"] * ef["motor_esc"]
    t_pow = (p_shaft * ef["figure_of_merit"]
             * math.sqrt(2 * RHO * area)) ** (2.0 / 3.0)
    t_max = min(t_rpm, t_pow)
    limit = "rpm" if t_rpm <= t_pow else "power"
    if "max_thrust_g" in mo:          # a datasheet number overrides
        t_max = mo["max_thrust_g"] / 1000.0 * G
        limit = "datasheet"

    tw = 4 * t_max / weight_n
    t_hover = weight_n / 4
    hover_frac = t_hover / t_max
    p_ideal = t_hover ** 1.5 / math.sqrt(2 * RHO * area)
    p_hover_motor = p_ideal / ef["figure_of_merit"] / ef["motor_esc"]
    p_hover = 4 * p_hover_motor
    energy_wh = ba["capacity_mah"] / 1000.0 * v_nom * ba["usable_fraction"]
    endurance_min = energy_wh / p_hover * 60.0
    q_over_t = pr["cq"] / pr["ct"] * d
    # Rotor speed at max thrust, for the Gazebo motor model (T = k w^2).
    omega_max = 2 * math.pi * math.sqrt(t_max / (pr["ct"] * RHO * d ** 4))

    arm = fr["diagonal_mm"] / 2000.0          # centre to motor, m
    a = arm / math.sqrt(2)                    # x/y offset of each motor
    inertia = _inertia(p, a)

    findings = []
    if tw < TW_MIN_ERROR:
        findings.append({"level": "ERROR", "check": "thrust_to_weight",
                         "message": f"T/W {tw:.2f} < {TW_MIN_ERROR}: too "
                                    "little thrust to control the vehicle"})
    elif tw < TW_MIN_WARN:
        findings.append({"level": "WARN", "check": "thrust_to_weight",
                         "message": f"T/W {tw:.2f} < {TW_MIN_WARN}: thin "
                                    "control margin"})
    if hover_frac > HOVER_FRACTION_MAX:
        findings.append({"level": "WARN", "check": "hover_fraction",
                         "message": f"hover needs {hover_frac:.0%} of max "
                                    f"thrust (> {HOVER_FRACTION_MAX:.0%})"})
    if d > 2 * a * 0.98:
        findings.append({"level": "ERROR", "check": "prop_clearance",
                         "message": "props overlap: prop diameter exceeds "
                                    "the motor-to-motor side spacing"})

    return {
        "kind": "design_estimate",
        "note": "First-order design estimates, not measurements.",
        "params_sha256": params_sha256(p),
        "all_up_mass_kg": _r(m),
        "weight_n": _r(weight_n),
        "nominal_voltage_v": _r(v_nom, 2),
        "max_thrust_per_motor_n": _r(t_max),
        "max_thrust_limited_by": limit,
        "thrust_rpm_limited_n": _r(t_rpm),
        "thrust_power_limited_n": _r(t_pow),
        "thrust_to_weight": _r(tw, 2),
        "hover_thrust_fraction": _r(hover_frac),
        "hover_power_w": _r(p_hover, 1),
        "hover_current_a": _r(p_hover / v_nom, 2),
        "usable_energy_wh": _r(energy_wh, 2),
        "endurance_min": _r(endurance_min, 1),
        "rotor_torque_to_thrust_m": _r(q_over_t, 5),
        "omega_max_rad_s": _r(omega_max, 1),
        "motor_constant": float(f"{t_max / omega_max ** 2:.6e}"),
        "arm_m": _r(arm, 4),
        "motor_offset_xy_m": _r(a, 4),
        "inertia_kg_m2": {k: float(f"{v:.6e}") for k, v in inertia.items()},
        "findings": findings,
    }


def _inertia(p: QuadParams, a: float) -> dict:
    """Body box (frame + battery + avionics + payload) plus motors and
    props as point masses at (+-a, +-a)."""
    r = p.raw
    body_kg = (r["frame"]["mass_g"] + r["battery"]["mass_g"]
               + r["avionics_g"] + r["payload_g"]) / 1000.0
    bx, by, bz = [v / 1000.0 for v in r["frame"].get("body_mm",
                                                       [150, 150, 60])]
    rot_kg = (r["motors"]["mass_g"] + r["props"]["mass_g"]) / 1000.0
    ixx = body_kg * (by ** 2 + bz ** 2) / 12 + 4 * rot_kg * a ** 2
    iyy = body_kg * (bx ** 2 + bz ** 2) / 12 + 4 * rot_kg * a ** 2
    izz = body_kg * (bx ** 2 + by ** 2) / 12 + 4 * rot_kg * 2 * a ** 2
    return {"ixx": ixx, "iyy": iyy, "izz": izz}


# PX4 quad-X numbering: 1 front-right CCW, 2 rear-left CCW,
# 3 front-left CW, 4 rear-right CW (matches 10040_sihsim_quadx / x500).
ROTORS = [(+1, +1, +1), (-1, -1, +1), (+1, -1, -1), (-1, +1, -1)]


def _ca_lines(est: dict) -> list[str]:
    a = est["motor_offset_xy_m"]
    km = est["rotor_torque_to_thrust_m"]
    lines = ["param set-default CA_AIRFRAME 0",
             "param set-default CA_ROTOR_COUNT 4"]
    for i, (sx, sy, spin) in enumerate(ROTORS):
        lines += [f"param set-default CA_ROTOR{i}_PX {sx * a:.4f}",
                  f"param set-default CA_ROTOR{i}_PY {sy * a:.4f}",
                  f"param set-default CA_ROTOR{i}_KM {spin * km:.5f}"]
    return lines


# Safety behaviour that is part of the design, not the test harness:
# return home at critical battery (land in place at emergency), and let
# control allocation drop a motor the failure detector reports as failed.
SAFETY_LINES = [
    "# Safety behaviour (part of the design)",
    "param set-default COM_LOW_BAT_ACT 3",
    "param set-default CA_FAILURE_MODE 1",
    "param set-default FD_ACT_EN 1",
]


def _header(p: QuadParams, est: dict, sim: str) -> list[str]:
    return ["#!/bin/sh", "#",
            f"# @name {p.name} ({sim})", "#", "# @type Quadrotor", "#",
            "# Generated by RobotForge (robotforge quad design) from the",
            f"# design params sha256 {est['params_sha256']}.",
            "# Simulation only: these values are design estimates.", "#", ""]


def px4_sih_airframe(p: QuadParams, est: dict) -> str:
    """PX4 v1.15 SITL airframe for SIH, the gate suite's simulator."""
    i = est["inertia_kg_m2"]
    lines = _header(p, est, "SIH") + [
        ". ${R}etc/init.d/rc.mc_defaults", "",
        "PX4_SIMULATOR=${PX4_SIMULATOR:=sihsim}",
        "PX4_SIM_MODEL=${PX4_SIM_MODEL:=quadx}", "",
        "param set-default SENS_EN_GPSSIM 1",
        "param set-default SENS_EN_BAROSIM 1",
        "param set-default SENS_EN_MAGSIM 1",
        "param set-default CBRK_SUPPLY_CHK 894281",
        "param set-default CBRK_IO_SAFETY 22027", "",
        *_ca_lines(est), "",
        "param set-default PWM_MAIN_FUNC1 101",
        "param set-default PWM_MAIN_FUNC2 102",
        "param set-default PWM_MAIN_FUNC3 103",
        "param set-default PWM_MAIN_FUNC4 104", "",
        "# Rigid body from the design",
        f"param set-default SIH_MASS {est['all_up_mass_kg']:.4f}",
        f"param set-default SIH_IXX {i['ixx']:.6f}",
        f"param set-default SIH_IYY {i['iyy']:.6f}",
        f"param set-default SIH_IZZ {i['izz']:.6f}",
        f"param set-default SIH_T_MAX {est['max_thrust_per_motor_n']:.4f}",
        f"param set-default SIH_Q_MAX "
        f"{est['max_thrust_per_motor_n'] * est['rotor_torque_to_thrust_m']:.5f}",
        f"param set-default SIH_L_ROLL {est['motor_offset_xy_m']:.4f}",
        f"param set-default SIH_L_PITCH {est['motor_offset_xy_m']:.4f}",
        f"param set-default SIH_T_TAU {p.raw['motor_time_constant_s']:.3f}",
        "", "# SIH thrust is linear in the motor command, so hover",
        "# throttle = hover thrust fraction.",
        f"param set-default MPC_THR_HOVER {est['hover_thrust_fraction']:.3f}",
        "param set-default THR_MDL_FAC 0", "",
        *SAFETY_LINES, "",
        "param set SIH_VEHICLE_TYPE 0", ""]
    return "\n".join(lines)


def px4_gz_airframe(p: QuadParams, est: dict) -> str:
    """PX4 v1.15 SITL airframe for Gazebo Sim, using the generated model."""
    lines = _header(p, est, "Gazebo") + [
        ". ${R}etc/init.d/rc.mc_defaults", "",
        "PX4_SIMULATOR=${PX4_SIMULATOR:=gz}",
        f"PX4_GZ_WORLD=${{PX4_GZ_WORLD:=default}}",
        f"PX4_SIM_MODEL=${{PX4_SIM_MODEL:=rf_{p.slug}}}", "",
        "param set-default SIM_GZ_EN 1",
        "param set-default SENS_EN_GPSSIM 1",
        "param set-default SENS_EN_BAROSIM 0",
        "param set-default SENS_EN_MAGSIM 1", "",
        *_ca_lines(est), ""]
    for n in range(1, 5):
        lines += [f"param set-default SIM_GZ_EC_FUNC{n} {100 + n}",
                  f"param set-default SIM_GZ_EC_MIN{n} 150",
                  f"param set-default SIM_GZ_EC_MAX{n} "
                  f"{int(round(est['omega_max_rad_s']))}"]
    lines += ["", f"param set-default MPC_THR_HOVER "
              f"{min(0.8, math.sqrt(est['hover_thrust_fraction'])):.3f}",
              "# Gazebo's motor model is quadratic in rotor speed, so",
              "# hover throttle ~ sqrt(hover thrust fraction).", "",
              *SAFETY_LINES, ""]
    return "\n".join(lines)


def gazebo_model(p: QuadParams, est: dict) -> tuple[str, str]:
    """(model.sdf, model.config) for Gazebo Sim, x500-style."""
    r = p.raw
    i = est["inertia_kg_m2"]
    a = est["motor_offset_xy_m"]
    d = r["props"]["diameter_in"] * INCH
    bx, by, bz = [v / 1000.0 for v in r["frame"].get("body_mm",
                                                       [150, 150, 60])]
    rot_kg = (r["motors"]["mass_g"] + r["props"]["mass_g"]) / 1000.0
    body_kg = est["all_up_mass_kg"] - 4 * rot_kg
    name = f"rf_{p.slug}"
    sdf = ET.Element("sdf", version="1.9")
    model = ET.SubElement(sdf, "model", name=name)
    ET.SubElement(model, "self_collide").text = "false"
    base = ET.SubElement(model, "link", name="base_link")
    _inertial(base, body_kg, i["ixx"] - 4 * rot_kg * a ** 2,
              i["iyy"] - 4 * rot_kg * a ** 2,
              i["izz"] - 8 * rot_kg * a ** 2)
    _box(base, "body", (bx, by, bz))
    arm_len = est["arm_m"] * 2
    for k, yaw in enumerate((45, -45)):
        v = ET.SubElement(base, "visual", name=f"arm_{k}")
        ET.SubElement(v, "pose").text = f"0 0 0 0 0 {math.radians(yaw):.4f}"
        b = ET.SubElement(ET.SubElement(v, "geometry"), "box")
        ET.SubElement(b, "size").text = f"{arm_len:.4f} 0.02 0.01"
    for n, (sx, sy, spin) in enumerate(ROTORS):
        link = ET.SubElement(model, "link", name=f"rotor_{n}")
        ET.SubElement(link, "pose").text = f"{sx * a:.4f} {sy * a:.4f} " \
                                           f"{bz / 2 + 0.02:.4f} 0 0 0"
        mr = rot_kg
        _inertial(link, mr, mr * d ** 2 / 12, mr * d ** 2 / 12,
                  mr * d ** 2 / 12)
        vis = ET.SubElement(link, "visual", name=f"rotor_{n}_visual")
        g = ET.SubElement(vis, "geometry")
        c = ET.SubElement(g, "cylinder")
        ET.SubElement(c, "radius").text = f"{d / 2:.4f}"
        ET.SubElement(c, "length").text = "0.005"
        joint = ET.SubElement(model, "joint", name=f"rotor_{n}_joint",
                              type="revolute")
        ET.SubElement(joint, "parent").text = "base_link"
        ET.SubElement(joint, "child").text = f"rotor_{n}"
        ax = ET.SubElement(joint, "axis")
        ET.SubElement(ax, "xyz").text = "0 0 1"
        lim = ET.SubElement(ax, "limit")
        ET.SubElement(lim, "lower").text = "-1e+16"
        ET.SubElement(lim, "upper").text = "1e+16"
        plug = ET.SubElement(model, "plugin",
                             filename="gz-sim-multicopter-motor-model-system",
                             name="gz::sim::systems::MulticopterMotorModel")
        for tag, val in [
                ("jointName", f"rotor_{n}_joint"),
                ("linkName", f"rotor_{n}"),
                ("turningDirection", "ccw" if spin > 0 else "cw"),
                ("timeConstantUp", "0.0125"),
                ("timeConstantDown", "0.025"),
                ("maxRotVelocity", f"{est['omega_max_rad_s']:.1f}"),
                ("motorConstant", f"{est['motor_constant']:.6e}"),
                ("momentConstant", f"{est['rotor_torque_to_thrust_m']:.5f}"),
                ("commandSubTopic", "command/motor_speed"),
                ("motorNumber", str(n)),
                ("rotorDragCoefficient", "8.06428e-05"),
                ("rollingMomentCoefficient", "1e-06"),
                ("rotorVelocitySlowdownSim", "10"),
                ("motorType", "velocity")]:
            ET.SubElement(plug, tag).text = val
    for fn, nm in [("gz-sim-imu-system", "gz::sim::systems::Imu"),
                   ("gz-sim-air-pressure-system",
                    "gz::sim::systems::AirPressure"),
                   ("gz-sim-magnetometer-system",
                    "gz::sim::systems::Magnetometer"),
                   ("gz-sim-navsat-system", "gz::sim::systems::NavSat")]:
        ET.SubElement(model, "plugin", filename=fn, name=nm)
    for st, nm in [("imu", "imu_sensor"), ("air_pressure", "air_pressure"),
                   ("magnetometer", "magnetometer_sensor"),
                   ("navsat", "navsat_sensor")]:
        s = ET.SubElement(base, "sensor", name=nm, type=st)
        ET.SubElement(s, "always_on").text = "1"
        ET.SubElement(s, "update_rate").text = "250" if st == "imu" else "50"
    ET.indent(sdf)
    sdf_text = '<?xml version="1.0"?>\n' + ET.tostring(sdf, "unicode") + "\n"

    cfg = ET.Element("model")
    ET.SubElement(cfg, "name").text = name
    ET.SubElement(cfg, "version").text = "1.0"
    ET.SubElement(cfg, "sdf", version="1.9").text = "model.sdf"
    au = ET.SubElement(cfg, "author")
    ET.SubElement(au, "name").text = "RobotForge (generated)"
    ET.SubElement(cfg, "description").text = (
        f"{p.name}: generated from design params sha256 "
        f"{est['params_sha256'][:12]}. Design estimates, simulation only.")
    ET.indent(cfg)
    cfg_text = '<?xml version="1.0"?>\n' + ET.tostring(cfg, "unicode") + "\n"
    return sdf_text, cfg_text


def _inertial(link, mass, ixx, iyy, izz):
    inn = ET.SubElement(link, "inertial")
    ET.SubElement(inn, "mass").text = f"{mass:.5f}"
    it = ET.SubElement(inn, "inertia")
    for tag, v in [("ixx", ixx), ("ixy", 0), ("ixz", 0), ("iyy", iyy),
                   ("iyz", 0), ("izz", izz)]:
        diagonal = tag[1] == tag[2]
        ET.SubElement(it, tag).text = f"{max(v, 1e-7) if diagonal else v:.6e}"


def _box(link, name, size):
    for kind in ("visual", "collision"):
        el = ET.SubElement(link, kind, name=f"{name}_{kind}")
        g = ET.SubElement(el, "geometry")
        b = ET.SubElement(g, "box")
        ET.SubElement(b, "size").text = " ".join(f"{s:.4f}" for s in size)


def write_design(p: QuadParams, out_dir: Path) -> dict:
    """Write estimates + both airframes + the Gazebo model. Returns the
    estimate dict with the file list."""
    out_dir = Path(out_dir)
    est = estimate(p)
    files = {
        "estimate.json": json.dumps(est, indent=2) + "\n",
        f"px4/{SIH_AIRFRAME_ID}_rf_{p.slug}_sih": px4_sih_airframe(p, est),
        f"px4/{GZ_AIRFRAME_ID}_gz_rf_{p.slug}": px4_gz_airframe(p, est),
    }
    sdf, cfg = gazebo_model(p, est)
    files[f"gazebo/rf_{p.slug}/model.sdf"] = sdf
    files[f"gazebo/rf_{p.slug}/model.config"] = cfg
    for rel, text in files.items():
        path = out_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    est = dict(est, files=sorted(files))
    return est


def format_estimate(p: QuadParams, est: dict) -> str:
    lines = [f"{p.name} — design estimates (not measurements)",
             f"  all-up mass        {est['all_up_mass_kg']:.3f} kg",
             f"  max thrust/motor   {est['max_thrust_per_motor_n']:.2f} N "
             f"({est['max_thrust_limited_by']}-limited)",
             f"  thrust-to-weight   {est['thrust_to_weight']:.2f}",
             f"  hover thrust       {est['hover_thrust_fraction']:.0%} of max",
             f"  hover power        {est['hover_power_w']:.0f} W "
             f"({est['hover_current_a']:.1f} A)",
             f"  endurance          {est['endurance_min']:.1f} min "
             "(hover, usable energy)"]
    for f in est["findings"]:
        lines.append(f"  {f['level']}: {f['message']}")
    return "\n".join(lines)
