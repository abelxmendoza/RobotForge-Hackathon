"""Model-literacy check: does the robot's URDF agree with its MJCF?

Two official descriptions of one robot are parsed straight from their
files, and every difference is listed: joints present in one file only,
joint type, joint limits, actuator effort limits, link/body masses and
total mass. A mismatch is a finding about the published models, reported
as is; nothing is reconciled or averaged away.

What the comparison understands about the two formats (and says so in
the report):

- MJCF has no fixed joints. A URDF link hanging off a fixed joint is
  either merged into its parent body or dropped. For each such link the
  report says whether the parent's MJCF mass equals the parent's URDF
  mass plus the fixed children's masses (merged) or not.
- The URDF's floating base joint and the MJCF <freejoint> are the same
  thing; both are matched as the floating base.
- MJCF effort limits live on actuators (``forcerange``), URDF effort
  limits on joints (``limit effort``). They are compared per joint.
- MJCF hinge ranges are degrees unless ``<compiler angle="radian">``;
  they are converted to radians before comparing.
- URDF ``velocity`` limits have no MJCF counterpart; they are listed as
  unmatched, not as mismatches.

Standard library only (xml.etree).
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

# Two numbers from two files are "equal" when they agree to this
# absolute tolerance — far below the 3-6 printed digits both files use.
ABS_TOL = 1e-9

URDF_MOVING = {"revolute", "continuous", "prismatic"}
MJCF_TO_URDF_TYPE = {"hinge": "revolute", "slide": "prismatic",
                     "ball": "ball", "free": "floating"}


@dataclass
class Joint:
    name: str
    type: str                      # URDF vocabulary: revolute/prismatic/fixed/floating/...
    lower: float | None = None
    upper: float | None = None
    effort: float | None = None
    velocity: float | None = None
    parent: str | None = None
    child: str | None = None


@dataclass
class ModelFacts:
    fmt: str                       # "URDF" | "MJCF"
    name: str
    joints: dict[str, Joint] = field(default_factory=dict)
    masses: dict[str, float] = field(default_factory=dict)  # link/body -> kg

    @property
    def total_mass(self) -> float:
        return sum(self.masses.values())

    def moving(self) -> dict[str, Joint]:
        return {n: j for n, j in self.joints.items()
                if j.type not in ("fixed", "floating")}


def _f(v) -> float | None:
    return None if v is None else float(v)


def parse_urdf(path: Path) -> ModelFacts:
    root = ET.parse(path).getroot()
    facts = ModelFacts("URDF", root.get("name", ""))
    for link in root.findall("link"):
        m = link.find("inertial/mass")
        if m is not None:
            facts.masses[link.get("name")] = float(m.get("value"))
    for j in root.findall("joint"):
        lim = j.find("limit")
        facts.joints[j.get("name")] = Joint(
            name=j.get("name"), type=j.get("type"),
            lower=_f(lim.get("lower")) if lim is not None else None,
            upper=_f(lim.get("upper")) if lim is not None else None,
            effort=_f(lim.get("effort")) if lim is not None else None,
            velocity=_f(lim.get("velocity")) if lim is not None else None,
            parent=j.find("parent").get("link"),
            child=j.find("child").get("link"))
    return facts


def _forcerange(act) -> float | None:
    fr = act.get("forcerange") or act.get("ctrlrange")
    if not fr:
        return None
    lo, hi = (float(x) for x in fr.split())
    return max(abs(lo), abs(hi))


def parse_mjcf(path: Path) -> ModelFacts:
    """Bodies, joints and actuators under <worldbody>/<actuator>.

    Joint ranges and masses are read from the elements themselves (the
    G1's MJCF writes them explicitly); a joint without a ``range`` is
    reported with no limits rather than guessed from defaults."""
    root = ET.parse(path).getroot()
    facts = ModelFacts("MJCF", root.get("model", ""))
    wb = root.find("worldbody")
    # MJCF hinge ranges are in degrees unless <compiler angle="radian">;
    # URDF limits are always radians, so convert before comparing.
    comp = root.find("compiler")
    in_degrees = (comp.get("angle", "degree") if comp is not None
                  else "degree") == "degree"

    def walk(body, parent_name):
        name = body.get("name")
        inert = body.find("inertial")
        if inert is not None:
            facts.masses[name] = float(inert.get("mass"))
        for fj in body.findall("freejoint"):
            facts.joints[fj.get("name") or "freejoint"] = Joint(
                name=fj.get("name") or "freejoint", type="floating",
                parent=parent_name, child=name)
        for j in body.findall("joint"):
            rng = j.get("range")
            lo, hi = (float(x) for x in rng.split()) if rng else (None, None)
            jtype = MJCF_TO_URDF_TYPE.get(j.get("type", "hinge"), j.get("type"))
            if rng and in_degrees and jtype == "revolute":
                lo, hi = math.radians(lo), math.radians(hi)
            facts.joints[j.get("name")] = Joint(
                name=j.get("name"), type=jtype, lower=lo, upper=hi,
                parent=parent_name, child=name)
        for child in body.findall("body"):
            walk(child, name)

    for b in wb.findall("body"):
        walk(b, "world")
    act = root.find("actuator")
    if act is not None:
        for a in act:
            jn = a.get("joint")
            if jn in facts.joints:
                facts.joints[jn].effort = _forcerange(a)
    return facts


# A numeric difference no bigger than this is the two files printing the
# same value to different digits (e.g. 1.614429558 vs 1.61443). It is
# still listed — labelled "rounding" so it can't hide a real finding.
ROUNDING = 1e-5


def _size(a, b) -> str:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return "rounding" if abs(a - b) <= ROUNDING else "substantive"
    return "structural"


def _differs(a, b) -> bool:
    if a is None or b is None:
        return (a is None) != (b is None)
    return abs(a - b) > ABS_TOL


def compare(urdf: ModelFacts, mjcf: ModelFacts) -> dict:
    """Every difference between the two descriptions, as a list of
    findings plus a summary. Findings are data, not a verdict."""
    out: list[dict] = []

    def add(kind, subject, urdf_v, mjcf_v, note=""):
        d = {"kind": kind, "subject": subject, "urdf": urdf_v, "mjcf": mjcf_v,
             "size": _size(urdf_v, mjcf_v)}
        if note:
            d["note"] = note
        out.append(d)

    # --- joints ----------------------------------------------------------
    u_mov, m_mov = urdf.moving(), mjcf.moving()
    for n in sorted(set(u_mov) - set(m_mov)):
        add("joint_only_in_urdf", n, u_mov[n].type, None)
    for n in sorted(set(m_mov) - set(u_mov)):
        add("joint_only_in_mjcf", n, None, m_mov[n].type)
    for n in sorted(set(u_mov) & set(m_mov)):
        u, m = u_mov[n], m_mov[n]
        if u.type != m.type and not (u.type == "continuous" and m.type == "revolute"):
            add("joint_type", n, u.type, m.type)
        for attr in ("lower", "upper"):
            if _differs(getattr(u, attr), getattr(m, attr)):
                add(f"joint_limit_{attr}", n, getattr(u, attr), getattr(m, attr))
        if _differs(u.effort, m.effort):
            add("joint_effort", n, u.effort, m.effort,
                "URDF <limit effort> vs MJCF actuator forcerange")

    # --- links / bodies --------------------------------------------------
    fixed_children: dict[str, list[str]] = {}
    for j in urdf.joints.values():
        if j.type == "fixed":
            fixed_children.setdefault(j.parent, []).append(j.child)
    merged_report = []
    for link in sorted(set(urdf.masses) - set(mjcf.masses)):
        parent = next((j.parent for j in urdf.joints.values()
                       if j.child == link and j.type == "fixed"), None)
        add("link_only_in_urdf", link, urdf.masses[link], None,
            f"fixed to {parent}" if parent else "not attached by a fixed joint")
    for parent, kids in sorted(fixed_children.items()):
        gone = [k for k in kids if k not in mjcf.masses and k in urdf.masses]
        if not gone or parent not in mjcf.masses or parent not in urdf.masses:
            continue
        expect = urdf.masses[parent] + sum(urdf.masses[k] for k in gone)
        merged_report.append({
            "parent": parent, "fixed_children": gone,
            "urdf_parent_plus_children_kg": round(expect, 9),
            "mjcf_parent_kg": mjcf.masses[parent],
            "merged": abs(expect - mjcf.masses[parent]) <= 1e-6})
    for body in sorted(set(mjcf.masses) - set(urdf.masses)):
        add("body_only_in_mjcf", body, None, mjcf.masses[body])
    for name in sorted(set(urdf.masses) & set(mjcf.masses)):
        if _differs(urdf.masses[name], mjcf.masses[name]):
            add("link_mass", name, urdf.masses[name], mjcf.masses[name])

    tu, tm = round(urdf.total_mass, 9), round(mjcf.total_mass, 9)
    if _differs(tu, tm):
        add("total_mass", "robot", tu, tm,
            f"difference {tm - tu:+.6f} kg ({(tm - tu) / tu * 100:+.3f}%)")

    unmatched = sorted(n for n, j in u_mov.items()
                       if j.velocity is not None and n in m_mov)
    kinds: dict[str, int] = {}
    sizes: dict[str, int] = {}
    for f in out:
        kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
        sizes[f["size"]] = sizes.get(f["size"], 0) + 1
    return {
        "check": "model_literacy",
        "result": "MISMATCHES" if out else "MATCH",
        "models": {
            "urdf": {"name": urdf.name, "moving_joints": len(u_mov),
                     "links_with_mass": len(urdf.masses),
                     "total_mass_kg": tu},
            "mjcf": {"name": mjcf.name, "moving_joints": len(m_mov),
                     "bodies_with_mass": len(mjcf.masses),
                     "total_mass_kg": tm},
        },
        "summary": {"mismatches": len(out),
                    "by_kind": dict(sorted(kinds.items())),
                    "by_size": dict(sorted(sizes.items()))},
        "mismatches": out,
        "fixed_link_merges": merged_report,
        "not_compared": {
            "urdf_velocity_limits": (f"{len(unmatched)} joints carry a URDF "
                                     "velocity limit; MJCF has no "
                                     "equivalent field"),
        },
        "tolerance": (f"listed when values differ by more than {ABS_TOL}; "
                      f"differences up to {ROUNDING} are labelled 'rounding'"),
        "scope": ("A comparison of two published files. A mismatch means the "
                  "files disagree; it does not say which one matches the "
                  "hardware."),
    }


def compare_files(urdf_path: Path, mjcf_path: Path) -> dict:
    return compare(parse_urdf(Path(urdf_path)), parse_mjcf(Path(mjcf_path)))
