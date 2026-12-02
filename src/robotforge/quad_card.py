"""Design card for a gated quadcopter: the template later air classes copy.

Every number on the card carries a ``status``:

- ``MEASURED``  read from one gate run's ULog. ``trace`` names the run id,
                the ULog's sha256 and the metric key, so anyone can re-open
                the log and get the same number.
- ``INPUT``     a design parameter or a sum of them (mass). Not a claim
                about performance.
- ``UNTRACED``  a design estimate no simulation run measured. Shown with
                the reason, never smoothed into a measured number.

The card's label is "Verified in simulation" only when every gate in the
suite passed, in runs made from the exact params on the card (same
params sha256). Otherwise it says which gates failed.
"""
from __future__ import annotations

import json
from pathlib import Path

from .quad import QuadParams, estimate, params_sha256
from .quad_gate import GATES

LABEL_PASS = "Verified in simulation"


def _num(name, value, unit, status, *, trace=None, reason=None, note=None):
    out = {"name": name, "value": value, "unit": unit, "status": status}
    if trace:
        out["trace"] = trace
    if reason:
        out["reason"] = reason
    if note:
        out["note"] = note
    return out


def _trace(run: dict, key: str) -> dict:
    return {"run_id": run["run_id"], "gate": run["gate"],
            "metric": f"metrics.{key}",
            "ulog_sha256": (run.get("ulog") or {}).get("sha256")}


def build_card(p: QuadParams, runs: list[dict]) -> dict:
    est = estimate(p)
    sha = params_sha256(p)
    by_gate: dict[str, dict] = {}
    stale = []
    for r in runs:
        if r["params_sha256"] != sha:
            stale.append(r["run_id"])
            continue
        by_gate[r["gate"]] = r          # last run of a gate wins
    gates = []
    for g in GATES:
        r = by_gate.get(g)
        if r is None:
            gates.append({"gate": g, "verdict": "NOT_RUN"})
            continue
        gates.append({"gate": g, "verdict": r["verdict"],
                      "run_id": r["run_id"],
                      "ulog_sha256": (r.get("ulog") or {}).get("sha256"),
                      "checks": r["checks"]})
    failed = [g["gate"] for g in gates if g["verdict"] != "PASS"]
    label = LABEL_PASS if not failed else (
        f"Not verified: {len(failed)} of {len(GATES)} gates did not pass "
        f"({', '.join(failed)})")

    def m(gate, key):
        r = by_gate.get(gate)
        if r is None or r["metrics"].get("error"):
            return None, None
        return r["metrics"].get(key), r

    numbers = [
        _num("All-up mass", est["all_up_mass_kg"], "kg", "INPUT",
             note="sum of the part masses in the params"),
        _num("Thrust-to-weight (design estimate)", est["thrust_to_weight"],
             "", "UNTRACED",
             reason="momentum-theory estimate; SIH takes max thrust as an "
                    "input (SIH_T_MAX), so no run measures it"),
    ]
    v, r = m("hover", "hover_thrust_fraction")
    if v is not None:
        numbers.append(_num("Hover thrust fraction", v, "of max", "MEASURED",
                            trace=_trace(r, "hover_thrust_fraction"),
                            note=f"design estimate "
                                 f"{est['hover_thrust_fraction']}"))
        numbers.append(_num(
            "Thrust-to-weight implied by hover", round(1 / v, 2), "",
            "MEASURED", trace=_trace(r, "hover_thrust_fraction"),
            note="1 / measured hover fraction. Confirms the airframe flies "
                 "at the predicted fraction; it does not test the motor and "
                 "prop thrust estimate, which SIH takes as given."))
    else:
        numbers.append(_num("Hover thrust fraction",
                            est["hover_thrust_fraction"], "of max",
                            "UNTRACED", reason="no passing-data hover run"))
    for label_, key, unit in [("Hover power", "hover_power_w", "W"),
                              ("Hover current", "hover_current_a", "A"),
                              ("Endurance (hover)", "endurance_min", "min")]:
        numbers.append(_num(
            label_ + " (design estimate)", est[key], unit, "UNTRACED",
            reason="SIH has no power model and its battery drains on a "
                   "timer, so no run measures power or endurance"))
    for gate, key, name, unit in [
            ("takeoff", "time_to_95pct_s", "Climb to 95 % of 10 m", "s"),
            ("takeoff", "overshoot_m", "Takeoff overshoot", "m"),
            ("hover", "horizontal_max_m", "Hover hold, horizontal (truth)",
             "m"),
            ("hover", "vertical_max_m", "Hover hold, vertical (truth)", "m"),
            ("hover", "estimate_horizontal_max_m",
             "Hover hold, horizontal (PX4 estimate)", "m"),
            ("hover", "tilt_max_deg", "Hover max tilt", "deg"),
            ("mission", "cross_track_max_m", "Mission cross-track max", "m"),
            ("mission", "landed_disarmed_s", "Mission time to disarm", "s"),
            ("mission", "landing_from_home_m", "Mission landing from home",
             "m"),
            ("motor_out", "detect_s", "Motor-out: failure flagged after",
             "s"),
            ("motor_out", "impact_radius_m", "Motor-out: impact from failure "
             "point", "m"),
            ("motor_out", "impact_speed_m_s", "Motor-out: impact speed",
             "m/s"),
            ("low_battery_rtl", "rtl_delay_s",
             "Low battery: RTL after critical", "s"),
            ("low_battery_rtl", "landing_from_home_m",
             "Low battery: landing from home", "m")]:
        v, r = m(gate, key)
        if r is None:
            numbers.append(_num(name, None, unit, "UNTRACED",
                                reason=f"{gate} gate has no usable run"))
        elif v is None:
            numbers.append(_num(name, None, unit, "UNTRACED",
                                reason="not reached in the run",
                                trace=_trace(r, key)))
        else:
            numbers.append(_num(name, v, unit, "MEASURED",
                                trace=_trace(r, key)))

    any_run = next(iter(by_gate.values()), None)
    prov = any_run["provenance"] if any_run else {}
    return {
        "card": "quadcopter_design_card",
        "design": p.name,
        "params_sha256": sha,
        "label": label,
        "verified_in_simulation": not failed,
        "simulator": prov.get("simulator"),
        "px4_version": prov.get("px4_version"),
        "px4_patch": prov.get("px4_patch"),
        "thresholds_status": prov.get("thresholds_status"),
        "gates": gates,
        "numbers": numbers,
        "design_findings": est["findings"],
        "ignored_runs_params_changed": stale,
        "scope": [
            "Simulation only. No real flight hours exist and none are "
            "claimed.",
            "Flown in PX4 SITL with SIH: rigid body, first-order motors, "
            "linear thrust, drag, ground contact, PX4's simulated sensor "
            "noise. Not modelled: prop aerodynamics, battery sag, wind.",
            "The generated Gazebo model was not flown in these runs.",
        ],
    }


def load_runs(paths: list[Path]) -> list[dict]:
    runs = []
    for p in paths:
        p = Path(p)
        if p.is_file():
            files = [p]
        elif (p / "run.json").is_file():       # one run folder
            files = [p / "run.json"]
        else:                                  # a folder of run folders
            files = sorted(p.glob("*/run.json"))
        for f in files:
            runs.append(json.loads(f.read_text()))
    runs.sort(key=lambda r: r["started_utc"])
    return runs


def format_card(card: dict) -> str:
    lines = [f"{card['design']} — {card['label']}",
             f"  simulator: {card['simulator']} ({card['px4_version']})", ""]
    for g in card["gates"]:
        lines.append(f"  {g['gate']:<16} {g['verdict']:<8} "
                     f"{g.get('run_id', '')}")
    lines.append("")
    for n in card["numbers"]:
        val = "—" if n["value"] is None else n["value"]
        tag = n["status"]
        lines.append(f"  [{tag:<8}] {n['name']}: {val} {n['unit']}".rstrip())
    return "\n".join(lines)


# ------------------------------------------------------------------ HTML

_CSS = """
:root{--bg:#f5f6f8;--panel:#ffffff;--ink:#17202b;--muted:#5b6675;--rule:#d9dee5;
--accent:#c2560f;--pass:#1d7a46;--pass-bg:#e3f3e9;--fail:#b4232a;--fail-bg:#fbe5e6;
--info:#3b5b86;--info-bg:#e6edf6;--warn:#8a5a00;--warn-bg:#fbf0d9;
--sans:"IBM Plex Sans",system-ui,sans-serif;--mono:"IBM Plex Mono",ui-monospace,monospace}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#11161d;--panel:#182029;
--ink:#e6eaf0;--muted:#9aa5b3;--rule:#2b3542;--accent:#f08a43;--pass:#6fd39a;--pass-bg:#173526;
--fail:#ff8a8f;--fail-bg:#3a1c1f;--info:#9dbbe6;--info-bg:#1c2a3c;--warn:#f0c46a;--warn-bg:#3a2e14;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#11161d;--panel:#182029;--ink:#e6eaf0;--muted:#9aa5b3;--rule:#2b3542;
--accent:#f08a43;--pass:#6fd39a;--pass-bg:#173526;--fail:#ff8a8f;--fail-bg:#3a1c1f;--info:#9dbbe6;
--info-bg:#1c2a3c;--warn:#f0c46a;--warn-bg:#3a2e14;color-scheme:dark}
body{background:var(--bg);color:var(--ink);font:15px/1.5 var(--sans)}
.wrap{max-width:980px;margin:0 auto;padding-block:28px 48px;
padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px));
display:grid;gap:22px}
.eyebrow{font:600 12px/1 var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--accent)}
h1{font:600 30px/1.15 var(--sans);margin:6px 0 4px;text-wrap:balance}
h2{font:600 13px/1 var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:0 0 10px}
.sub{color:var(--muted);margin:0}
.label{display:inline-flex;gap:8px;align-items:center;padding:8px 12px;border-radius:6px;font-weight:600;margin-top:12px}
.label.ok{background:var(--pass-bg);color:var(--pass)}.label.no{background:var(--fail-bg);color:var(--fail)}
.panel{background:var(--panel);border:1px solid var(--rule);border-radius:8px;padding:16px 18px;min-width:0}
.specs{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px 20px}
.specs div{display:grid;gap:2px}.specs dt{font:12px var(--mono);color:var(--muted)}
.specs dd{margin:0;font-weight:600;font-variant-numeric:tabular-nums}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th{text-align:left;font:600 12px var(--mono);color:var(--muted);padding:6px 10px;border-bottom:1px solid var(--rule);white-space:nowrap}
td{padding:8px 10px;border-bottom:1px solid var(--rule);vertical-align:top}
tr:last-child td{border-bottom:0}
.mono{font-family:var(--mono);font-size:12.5px}
.muted{color:var(--muted)}
.pill{display:inline-block;font:600 11px/1 var(--mono);letter-spacing:.04em;padding:4px 7px;border-radius:4px;white-space:nowrap}
.PASS,.MEASURED{background:var(--pass-bg);color:var(--pass)}
.FAIL,.NOT_RUN{background:var(--fail-bg);color:var(--fail)}
.INFO,.INPUT{background:var(--info-bg);color:var(--info)}
.UNTRACED{background:var(--warn-bg);color:var(--warn)}
.checks{display:grid;gap:3px;margin-top:6px}
.checks span{font-size:13px}
ul.scope{margin:0;padding-left:18px;display:grid;gap:4px}
.note{font-size:13px;color:var(--muted)}
@media (max-width:640px){h1{font-size:24px}td,th{padding:6px 6px}}
"""


def _e(x) -> str:
    import html
    return html.escape("" if x is None else str(x))


def render_html(card: dict, p: QuadParams) -> str:
    r = p.raw
    ok = card["verified_in_simulation"]
    specs = [
        ("Frame (motor to motor)", f"{r['frame']['diagonal_mm']} mm"),
        ("Motors", f"4 × {r['motors'].get('name', '')} "
                   f"{r['motors']['kv']} KV"),
        ("Props", f"{r['props']['diameter_in']}×{r['props']['pitch_in']} in"),
        ("Battery", f"{r['battery']['cells']}S "
                    f"{r['battery']['capacity_mah']} mAh"),
        ("All-up mass", next(f"{n['value']} kg" for n in card["numbers"]
                             if n["name"] == "All-up mass")),
        ("Params sha256", card["params_sha256"][:12]),
    ]
    out = [
        "<title>" + _e(card["design"]) + "</title>",
        '<meta name="claude:viewport-fit-sides" content="cover">',
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
        'family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@400;600'
        '&display=swap">',
        "<style>" + _CSS + "</style>",
        '<main class="wrap">',
        "<header>",
        '<div class="eyebrow">RobotForge design card · multirotor · '
        "simulation only</div>",
        f"<h1>{_e(card['design'])}</h1>",
        f'<p class="sub">Flown in {_e(card["simulator"])}, PX4 '
        f'{_e(card["px4_version"])}. No real flight hours exist or are '
        "claimed.</p>",
        f'<div class="label {"ok" if ok else "no"}">{_e(card["label"])}</div>',
        "</header>",
        '<section class="panel"><h2>Design inputs</h2><dl class="specs">',
    ]
    for k, v in specs:
        out.append(f"<div><dt>{_e(k)}</dt><dd>{_e(v)}</dd></div>")
    out.append("</dl></section>")

    out.append('<section class="panel"><h2>Gate suite</h2><div class="scroll">'
               "<table><thead><tr><th>Gate</th><th>Verdict</th>"
               "<th>Checks (measured / limit)</th><th>Run</th></tr></thead>"
               "<tbody>")
    for g in card["gates"]:
        checks = "".join(
            f'<span><span class="pill {c["verdict"]}">{c["verdict"]}</span> '
            f'{_e(c["name"])}: <b>{_e(c["measured"])}</b>'
            + (f' / {_e(c["limit"])}' if c["limit"] is not None else "")
            + f' {_e(c["unit"])}</span>'
            for c in g.get("checks", []))
        run = (f'<span class="mono">{_e(g.get("run_id", "—"))}</span><br>'
               f'<span class="mono muted">ulog {_e((g.get("ulog_sha256") or "")[:12])}</span>'
               if g.get("run_id") else "—")
        out.append(f"<tr><td><b>{_e(g['gate'])}</b></td>"
                   f'<td><span class="pill {g["verdict"]}">{g["verdict"]}'
                   f"</span></td><td><div class=\"checks\">{checks}</div></td>"
                   f"<td>{run}</td></tr>")
    out.append("</tbody></table></div>")
    out.append(f'<p class="note">Thresholds: {_e(card["thresholds_status"])}.'
               "</p></section>")

    out.append('<section class="panel"><h2>Every number and where it came '
               'from</h2><div class="scroll"><table><thead><tr><th>Number'
               "</th><th>Value</th><th>Status</th><th>Source</th></tr>"
               "</thead><tbody>")
    for n in card["numbers"]:
        val = "—" if n["value"] is None else f"{n['value']} {n['unit']}"
        if n["status"] == "MEASURED":
            src = (f'<span class="mono">{_e(n["trace"]["run_id"])}</span> '
                   f'<span class="mono muted">{_e(n["trace"]["metric"])}</span>')
        elif n["status"] == "UNTRACED":
            src = _e(n.get("reason", ""))
        else:
            src = _e(n.get("note", ""))
        if n.get("note") and n["status"] == "MEASURED":
            src += f'<br><span class="note">{_e(n["note"])}</span>'
        out.append(f"<tr><td>{_e(n['name'])}</td><td><b>{_e(val)}</b></td>"
                   f'<td><span class="pill {n["status"]}">{n["status"]}'
                   f"</span></td><td>{src}</td></tr>")
    out.append("</tbody></table></div></section>")

    out.append('<section class="panel"><h2>Scope</h2><ul class="scope">')
    for s in card["scope"]:
        out.append(f"<li>{_e(s)}</li>")
    patch = (card.get("px4_patch") or {})
    if patch.get("diff_sha256"):
        out.append("<li>PX4 ran with one local patch (SIH honours motor "
                   "failure injection), diff sha256 "
                   f'<span class="mono">{_e(patch["diff_sha256"][:12])}</span>'
                   ".</li>")
    out.append("</ul></section></main>")
    return "\n".join(out) + "\n"
