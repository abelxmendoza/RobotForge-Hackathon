"""RobotForge command line: describe -> validate -> urdf (-> twin -> gate)."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

from . import __version__
from .cad import (is_estimated, kit_slug, render_stls, write_kit)
from .catalog import (Catalog, CatalogError, Robodex, format_catalog_summary,
                      format_part, format_robot)
from .site import build_site
from .describe import chat_live, describe_live, describe_mock
from .fixloop import format_loop, live_proposer, rules_proposer, run_loop
from .rover import check_rover, format_rover_report, rover_failed
from .gate import NoMotion, judge_motion_run, run_provenance
from .harness import (HarnessError, check_spec_data,
                      format_harness_report, has_errors as harness_errors)
from .listimport import import_list, render_text
from .lookup import (LookupError, format_pull, format_report, lookup_robot,
                     pull_candidate, report_to_dict)
from .kinds import KindError, format_kind_list, resolve_kind
from .photo import (draft_spec_from_document, draft_spec_from_photo,
                    locate_parts)
from .repair import apply_repairs, narrate, propose_repairs, render_proposal_md
from .simready import SimReadyError, load_props, parse_scene
from .spotter import format_card, save_dossier, spot_robot
from .specimen import build_specimen
from .stability import StabilityError, check_spec, format_stability_report
from .schema import RobotSpec, SpecError, spec_is_estimated
from .twin import (PHYSICS_MAX_STEP_S, TwinError, gazebo_version,
                   run_motion_check)
from .urdf import generate_urdf
from .validate import has_errors, validate


def _sam_concept_for_kind(kind: str) -> str | None:
    """Map a free-text visible-part kind to a SAM concept phrase.

    The vision model names parts in its own words ("drive wheel", "caster
    wheel", "depth_camera"), so matching is by substring, not exact key —
    an exact-key map silently skipped the cross-check on real output.
    """
    k = kind.lower()
    if "wheel" in k:
        return "wheel"
    if "camera" in k or "kinect" in k or "depth" in k:
        return "camera"
    if "lidar" in k or "laser" in k:
        return "lidar"
    if "ultrasonic" in k:
        return "ultrasonic sensor"
    return None


def _describe_photo(args) -> RobotSpec:
    """Photo intake: print the draft's provenance, then return its spec.

    The banner is not decoration: a photo has no scale reference, so every
    dimension in the returned spec is an estimate and must be confirmed
    before anyone trusts it downstream (validate/urdf/gate accept the spec
    unchanged, which is exactly why the warning travels with it here).
    """
    draft = draft_spec_from_photo(args.photo)
    print("*** PHOTO DRAFT — all dimensions ESTIMATED from photo — "
          "confirm before trusting ***")
    print(f"identity guess: {draft.identity_guess}")
    if draft.visible_parts:
        print("visible parts (per Muse Spark):")
        for part in draft.visible_parts:
            line = f"  - {part.kind} x{part.count}"
            if part.position:
                line += f" ({part.position})"
            if part.notes:
                line += f" — {part.notes}"
            print(line)
    else:
        print("visible parts: none reported by the vision draft")
    _sam_cross_check(args.photo, draft)
    return draft.spec


def _describe_document(args) -> int:
    """Document intake: transcribe a spec sheet / datasheet / blueprint.

    The opposite contract from photo mode: nothing here is estimated.
    Values are the document's printed values, carried over with their
    printed units alongside; a value the document does not print stays
    absent, so the draft may be partial on purpose.
    """
    draft = draft_spec_from_document(args.document)
    print("*** DOCUMENT DRAFT — values transcribed from the document; "
          "verify against the source ***")
    print(f"identity guess: {draft.identity_guess}")
    if draft.values:
        print("transcribed values (as printed):")
        for v in draft.values:
            print(f"  - {v.label}: {v.printed}  -> {v.field}")
    else:
        print("transcribed values: none reported by the document draft")
    for path in draft.dropped:
        print(f"  ! dropped {path}: the model put a number in the spec "
              "with no transcribed value behind it")
    text = json.dumps(draft.spec_data, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n")
        print(f"draft written to {args.out}")
    else:
        print(text)
    if draft.spec is not None:
        return _print_findings(draft.spec)
    print("note: the draft is PARTIAL — the document did not print "
          "everything a complete spec needs, and absent fields were "
          "left absent rather than filled in.")
    return 0


def _sam_cross_check(photo: str, draft) -> None:
    """Compare Spark's visible counts against SAM 3.1 region counts.

    Disagreements are printed verbatim, never reconciled silently: the two
    models looking at the same photo and differing IS the information.
    """
    by_concept: dict[str, int] = {}
    for part in draft.visible_parts:
        concept = _sam_concept_for_kind(part.kind)
        if concept:
            by_concept[concept] = by_concept.get(concept, 0) + part.count
    if not by_concept:
        return
    try:
        located = locate_parts(photo, list(by_concept))
    except SpecError as exc:
        print(f"SAM cross-check unavailable: {exc}")
        return
    for concept, spark_count in by_concept.items():
        sam_count = len(located.get(concept, []))
        verdict = "agree" if sam_count == spark_count else \
            "DISAGREE — flagging, not hiding"
        print(f"cross-check {concept}: Spark saw {spark_count} / "
              f"SAM found {sam_count} regions — {verdict}")


def _load_spec(path: str) -> RobotSpec:
    """Read + parse a spec file, file problems reported as SpecError.

    Every spec-taking command funnels through here so a missing or
    unreadable file is the usual clean 'spec error: ...' (exit 2),
    never a traceback. The parse half already raised SpecError; the
    file read was the gap.
    """
    try:
        text = Path(path).read_text()
    except OSError as exc:
        raise SpecError(
            f"cannot read spec file {path}: "
            f"{exc.strerror or exc}") from exc
    return RobotSpec.from_json(text)


def _print_findings(spec: RobotSpec) -> int:
    findings = validate(spec)
    for f in findings:
        print(f"[{f.severity}] {f.check}: {f.message}")
    return 1 if has_errors(findings) else 0



def _model_cmd(args) -> int:
    """fetch-models / model-check / mujoco-gate: official model files,
    verified against their pinned sha256, then compared or simulated."""
    from . import model_sources as ms
    root = Path(args.cache) if args.cache else None
    try:
        if args.cmd == "fetch-models":
            entries = ms.ensure_local(args.robot, root)
            for key, path in entries.items():
                print(f"{key}: {path} (all files sha256-verified)")
            return 0
        entries = ms.ensure_local(args.robot, root, fetch=False)
        man = ms.load_manifest(args.robot)
    except ms.ModelSourceError as exc:
        print(f"model error: {exc}", file=sys.stderr)
        return 2
    if args.cmd == "model-check":
        from .model_compare import compare_files
        mjcf_model = entries["mjcf"].parent.parent / man["sources"]["mjcf"].get(
            "model_file", man["sources"]["mjcf"]["entry"])
        rep = compare_files(entries["urdf"], mjcf_model)
        rep["sources"] = {k: {"repo": s["repo"], "commit": s["commit"],
                              "file": s.get("model_file", s["entry"]),
                              "licence": s["licence"]["spdx"]}
                          for k, s in man["sources"].items()}
        text = json.dumps(rep, indent=2)
        if args.out:
            Path(args.out).write_text(text + "\n")
            print(f"model check written to {args.out}")
        s = rep["summary"]
        print(f"{rep['result']}: {s['mismatches']} differences "
              f"{s['by_size']}", file=sys.stderr if not args.out else sys.stdout)
        if not args.out:
            print(text)
        return 0
    from . import mujoco_gate as mg
    try:
        ctl = mg.CONTROLLERS[args.controller]
        rep = (mg.sweep(args.robot, entries, man, seconds=args.seconds, controller=ctl)
               if args.sweep else
               mg.gate_report(args.robot, entries, man, seconds=args.seconds,
                              controller=ctl))
    except (RuntimeError, ValueError) as exc:
        print(f"mujoco-gate: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(rep, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n")
        print(f"gate report written to {args.out}")
    else:
        print(text)
    if args.sweep:
        for c in rep["cases"]:
            print(f"  {c['case']:<24} {c['verdict']:<5} "
                  f"{', '.join(c['failing_checks'])}", file=sys.stderr)
        return 0
    return 0 if rep["verdict"] == "PASS" else 1

QUAD_GATES = ("takeoff", "hover", "mission", "motor_out", "low_battery_rtl")


def _quad_cmd(args) -> int:
    from .quad import QuadError, format_estimate, load_params, write_design
    try:
        params = load_params(args.params)
    except (QuadError, OSError, json.JSONDecodeError) as e:
        print(f"quad: {e}", file=sys.stderr)
        return 2
    if args.quad_cmd == "design":
        from .quad import estimate
        est = write_design(params, Path(args.out)) if args.out \
            else estimate(params)
        print(format_estimate(params, est))
        if args.out:
            for f in est["files"]:
                print(f"  wrote {Path(args.out) / f}")
        return 1 if any(f["level"] == "ERROR" for f in est["findings"]) \
            else 0
    if args.quad_cmd == "gate":
        from .quad_gate import Px4, run_gate
        gates = args.gate or list(QUAD_GATES)
        px4 = Px4(Path(args.px4_build))
        if not px4.binary.exists():
            print(f"quad gate: no PX4 binary at {px4.binary} (build PX4 "
                  "with `make px4_sitl_default` first)", file=sys.stderr)
            return 2
        failed = 0
        for g in gates:
            rec = run_gate(g, params, px4, Path(args.runs), args.speed)
            print(f"{g:<16} {rec['verdict']:<6} {rec['run_id']}")
            for c in rec["checks"]:
                print(f"    {c['verdict']:<5} {c['name']}: {c['measured']} "
                      f"(limit {c['limit']} {c['unit']})")
            failed += rec["verdict"] != "PASS"
        return 1 if failed else 0
    if args.quad_cmd == "card":
        from .quad_card import build_card, format_card, load_runs
        card = build_card(params, load_runs([Path(r) for r in args.runs]))
        print(format_card(card))
        if args.out:
            Path(args.out).write_text(json.dumps(card, indent=2) + "\n")
            print(f"card written to {args.out}")
        if args.html:
            from .quad_card import render_html
            Path(args.html).write_text(render_html(card, params))
            print(f"card page written to {args.html}")
        return 0 if card["verified_in_simulation"] else 1
    return 2


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="robotforge")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("describe", help="natural language or photo -> spec JSON")
    d.add_argument("text", nargs="?", default=None)
    d.add_argument("--photo", metavar="IMAGE",
                   help="draft the spec from a robot photo instead of text "
                        "(all dimensions ESTIMATED; SAM cross-check included)")
    d.add_argument("--document", metavar="IMAGE",
                   help="transcribe the spec from a photo/scan of a spec "
                        "sheet, datasheet or blueprint (printed values "
                        "only; never inferred from drawing scale)")
    d.add_argument("--mock", action="store_true",
                   help="offline canned parse (no API key needed)")
    d.add_argument("--out", help="write spec JSON here (default: stdout)")

    lk = sub.add_parser("lookup", help="robot name -> public GitHub repos "
                                       "and model assets (licenses shown)")
    lk.add_argument("identity",
                    help='free-text robot name, e.g. "TurtleBot 3 Waffle Pi"')
    lk.add_argument("--pull", action="store_true",
                    help="download the best twin candidate + its repo "
                         "LICENSE into --out-dir, with a manifest")
    lk.add_argument("--json", action="store_true",
                    help="machine-readable report instead of text")
    lk.add_argument("--out-dir", default="build/lookup",
                    help="pull destination root (default: build/lookup)")

    sp = sub.add_parser("spot", help="photo of a real robot -> "
                                     "provenance dossier (identify, "
                                     "lookup, catalog match, parts, "
                                     "validated draft spec)")
    sp.add_argument("--photo", metavar="IMAGE",
                    help="photo of the spotted robot (vision draft; "
                         "needs the Meta connector environment)")
    sp.add_argument("--identity", metavar="NAME",
                    help="operator-provided identity (the photo model's "
                         "own guess is used when it has one)")
    sp.add_argument("--no-lookup", action="store_true",
                    help="skip the public GitHub lookup stage")
    sp.add_argument("--out", metavar="DIR",
                    help="write dossier.json + card.md here "
                         "(default: print the card)")

    ct = sub.add_parser("catalog", help="parts catalog + Robodex "
                                        "(numbered robot index)")
    ct.add_argument("section", nargs="?", choices=["robot", "part"],
                    help="robot <number-or-name> | part <name-or-id>; "
                         "no section prints the summary")
    ct.add_argument("query", nargs="?",
                    help="number, name or fragment to look up")
    ct.add_argument("--json", action="store_true",
                    help="machine-readable output instead of text")

    sr = sub.add_parser("simready", help="SimReady scene props for the "
                                         "gate world (NVIDIA dataset, "
                                         "CC BY 4.0) — list the recorded "
                                         "props; place them with "
                                         "run-gate --scene")
    sr.add_argument("--json", action="store_true",
                    help="machine-readable output instead of text")

    v = sub.add_parser("validate", help="engineering checks on a spec file")
    v.add_argument("spec")

    rv = sub.add_parser("rover", help="rover field checks: slope climb, step "
                        "climb, battery runtime (estimates with named "
                        "assumptions)")
    rv.add_argument("spec")
    rv.add_argument("--slope-deg", type=float, default=15.0)
    rv.add_argument("--step-m", type=float, default=0.05)
    rv.add_argument("--terrain", default="outdoor",
                    choices=("indoor", "outdoor", "rough"))
    rv.add_argument("--speed", type=float, default=0.5, help="m/s")
    rv.add_argument("--electronics-w", type=float, default=5.0)
    rv.add_argument("--target-min", type=float, default=30.0)
    rv.add_argument("--json", action="store_true")

    fx = sub.add_parser("fix", help="Forge loop: Muse Spark proposes spec "
                        "fixes, the validator re-checks (max 3 rounds)")
    fx.add_argument("spec")
    fx.add_argument("--mock", action="store_true",
                    help="offline rules proposer instead of Muse Spark")
    fx.add_argument("--warnings", action="store_true",
                    help="also try to clear WARN findings")
    fx.add_argument("--out", help="write the final spec JSON here")
    fx.add_argument("--json", action="store_true")

    sb = sub.add_parser("stability", help="static stability check for a "
                                          "legged robot spec (support-"
                                          "polygon computation from the "
                                          "spec — not a gate run)")
    sb.add_argument("spec")
    sb.add_argument("--json", action="store_true",
                    help="print the check report as JSON")
    sb.add_argument("--out", help="also write the JSON report here")
    sb.add_argument("--date", help="date to stamp into the report "
                                   "(YYYY-MM-DD; default: today)")

    hn = sub.add_parser("harness", help="electrical harness checks on a "
                                        "spec's wiring graph (voltage "
                                        "drop, ampacity, logic levels, "
                                        "rail budgets, connector match "
                                        "— CHECKED / PARTIAL / "
                                        "NOT_CHECKED, never a blanket "
                                        "pass)")
    hn.add_argument("spec")
    hn.add_argument("--json", action="store_true",
                    help="print the check report as JSON")
    hn.add_argument("--out", help="also write the JSON report here")
    hn.add_argument("--date", help="date to stamp into the report "
                                   "(YYYY-MM-DD; default: today)")

    u = sub.add_parser("urdf", help="generate URDF from a valid spec")
    u.add_argument("spec")
    u.add_argument("--out", required=True)

    cd = sub.add_parser("cad", help="generate a take-apart parts kit "
                                    "from a valid spec (OpenSCAD by "
                                    "default; build123d optional)")
    cd.add_argument("spec")
    cd.add_argument("--engine", choices=["openscad", "build123d"],
                    default="openscad",
                    help="kit back end (default: openscad — the .scad "
                         "kit, byte-identical for the same spec; "
                         "build123d emits per-part STEP + GLB solids "
                         "checked against the spec dimensions and "
                         "requires the optional build123d install)")
    cd.add_argument("--out-dir", default=None,
                    help="kit folder (default: build/cad/<robot-name>)")
    cd.add_argument("--stl", action="store_true",
                    help="also render per-part + assembly STLs if an "
                         "openscad binary is on PATH (skipped otherwise; "
                         "OpenSCAD engine only)")

    st = sub.add_parser("site", help="regenerate the web app pages (app/), "
                                     "legacy redirects and the landing "
                                     "page's robot row from catalog data")
    st.add_argument("--root", default=".",
                    help="repository root to write into (default: .)")

    g = sub.add_parser("run-gate", help="spawn the twin in headless Gazebo and "
                                       "run the motion acceptance gate")
    g.add_argument("spec")
    g.add_argument("--workdir", default="build/gate-run")
    g.add_argument("--drive-m", type=float, default=1.0)
    g.add_argument("--turn-deg", type=float, default=90.0)
    g.add_argument("--inject-wheel-scale", type=float, default=1.0,
                   help="fault injection: scale ONLY the physical wheel "
                        "geometry (odometry keeps the spec radius), to "
                        "prove the gate catches a lying robot")
    g.add_argument("--in-process", action="store_true",
                   help="run the Gazebo server in-process (gz.sim8) "
                        "instead of as a `gz sim` subprocess — for hosts "
                        "where cross-process gz-transport discovery "
                        "cannot work (no UDP); by default the subprocess "
                        "run is tried first and this is the fallback")
    g.add_argument("--repair", action="store_true",
                   help="fix-my-spec loop: on a FAIL, compute measured "
                        "repairs from the gate's suspects, write a repair "
                        "proposal + repaired spec into the workdir, and "
                        "re-run the gate on the repaired spec (one pass)")
    g.add_argument("--scene", metavar="PLACEMENTS", default=None,
                   help="SimReady props to place in the gate world as "
                        "static obstacles: id@x,y[,yaw_deg] separated "
                        "by ';' (see `robotforge simready` for ids), "
                        "e.g. --scene \"crate@1.5,0.5; scope@-1,2,90\"")

    rp = sub.add_parser("repair", help="compute a repaired spec from a "
                                       "failing gate report")
    rp.add_argument("spec")
    rp.add_argument("--report", required=True,
                    help="path to a gate-report.json from a failing run")
    rp.add_argument("--out", help="write the repaired spec JSON here "
                                  "(default: beside the report)")
    rp.add_argument("--no-narrate", action="store_true",
                    help="skip the Muse Spark narration of the proposal")

    li = sub.add_parser("import-list", help="paste a shopping/wish list -> "
                        "assembled robot draft, wiring, missing parts")
    li.add_argument("listfile", help="text file with the pasted list")
    li.add_argument("--out", help="write the JSON report here")

    sp = sub.add_parser("specimen", help="official URDF -> specimen "
                        "assembly tree (real parts, poses, tiers)")
    sp.add_argument("urdf", help="path to the robot's official URDF")
    sp.add_argument("--repo", required=True,
                    help="owner/name of the source repo on GitHub")
    sp.add_argument("--commit", required=True,
                    help="source commit SHA the meshes are pinned to")
    sp.add_argument("--package", required=True,
                    help="ROS package the URDF's package:// URLs use; "
                         "also its directory inside the repo")
    sp.add_argument("--robot", required=True, help="display name")
    sp.add_argument("--dex", required=True, help="Robodex id, e.g. #002")
    sp.add_argument("--license", required=True,
                    help="license of the source repo, e.g. Apache-2.0")
    sp.add_argument("--retrieved", required=True,
                    help="retrieval date, YYYY-MM-DD")
    sp.add_argument("--out", help="write the specimen JSON here")

    nw = sub.add_parser("new", help="start a custom robot from a "
                        "starter kind (see --list)")
    nw.add_argument("kind", nargs="?",
                    help="kind id, e.g. differential (omit with --list)")
    nw.add_argument("--list", action="store_true",
                    help="list the starter kinds and their gate packs")
    nw.add_argument("--size", choices=["S", "M", "L"],
                    help="size preset for the kind's big-three "
                         "parameters (where the kind defines one)")
    nw.add_argument("--set", action="append", default=[],
                    metavar="KEY=VALUE",
                    help="override a kind parameter, e.g. "
                         "--set wheel_diameter_mm=100 (repeatable)")
    nw.add_argument("--name", help="robot name for the starter spec")
    nw.add_argument("--out", help="write the spec/profile JSON here "
                    "(default: print it)")
    nw.add_argument("--json", action="store_true",
                    help="wrap the output with kind metadata")

    mc = sub.add_parser("mcp", help="run the read-only RobotForge MCP "
                        "server on stdio (for Claude Desktop / Claude Code)")
    mc.add_argument("--robots", help="folder of robots exported from the "
                    "Workshop (default: $ROBOTFORGE_ROBOTS_DIR; without "
                    "one, only the Robodex is served)")

    fm = sub.add_parser("fetch-models", help="download a robot's pinned "
                        "official model files into the model cache and check "
                        "every sha256 (catalog/models/<robot>.json)")
    fm.add_argument("robot", nargs="?", default="unitree-g1")
    fm.add_argument("--cache", help="cache folder (default: "
                    "$ROBOTFORGE_MODEL_CACHE or ~/.cache/robotforge/models)")
    mk = sub.add_parser("model-check", help="model-literacy check: list every "
                        "difference between a robot's official URDF and MJCF")
    mk.add_argument("robot", nargs="?", default="unitree-g1")
    mk.add_argument("--cache")
    mk.add_argument("--out", help="write the JSON report here")
    mg = sub.add_parser("mujoco-gate", help="headless MuJoCo stand gate on "
                        "the official MJCF (pip install mujoco); --sweep adds "
                        "mass/friction/joint-limit perturbations")
    mg.add_argument("robot", nargs="?", default="unitree-g1")
    mg.add_argument("--seconds", type=float, default=5.0)
    mg.add_argument("--sweep", action="store_true")
    mg.add_argument("--controller", choices=["hold", "ankle"], default="hold",
                    help="hold: the model's keyframe position hold only (default); "
                    "ankle: add the AnkleBalance centre-of-mass correction")
    mg.add_argument("--cache")
    mg.add_argument("--out", help="write the JSON report here")

    qd = sub.add_parser("quad", help="parametric quadcopter: design "
                        "estimates + PX4/Gazebo files, PX4 SITL gate suite, "
                        "design card (Air Vehicles Plan, phase 1)")
    qsub = qd.add_subparsers(dest="quad_cmd", required=True)
    qde = qsub.add_parser("design", help="params JSON -> estimates, PX4 "
                          "airframes (SIH + Gazebo) and a Gazebo model")
    qde.add_argument("params")
    qde.add_argument("--out", help="write the files to this folder")
    qga = qsub.add_parser("gate", help="fly the gate suite in PX4 SITL (SIH) "
                          "and judge each flight from its ULog")
    qga.add_argument("params")
    qga.add_argument("--px4-build", required=True,
                     help="PX4-Autopilot/build/px4_sitl_default")
    qga.add_argument("--runs", required=True, help="folder for run records")
    qga.add_argument("--gate", action="append", choices=list(QUAD_GATES),
                     help="run only these gates (repeatable)")
    qga.add_argument("--speed", type=float, default=1.0,
                     help="PX4_SIM_SPEED_FACTOR (default 1, real time)")
    qca = qsub.add_parser("card", help="build the design card from run "
                          "records; every number MEASURED or flagged")
    qca.add_argument("params")
    qca.add_argument("runs", nargs="+", help="run folders or run.json files")
    qca.add_argument("--out", help="write the card JSON here")
    qca.add_argument("--html", help="write the card as an HTML page here")

    args = p.parse_args(argv)
    if args.cmd == "quad":
        return _quad_cmd(args)
    if args.cmd in ("fetch-models", "model-check", "mujoco-gate"):
        return _model_cmd(args)
    if args.cmd == "mcp":
        from .mcp_server import main as mcp_main
        return mcp_main(args.robots)
    try:
        if args.cmd == "describe":
            if args.document:
                return _describe_document(args)
            if args.photo:
                spec = _describe_photo(args)
            elif args.text is not None:
                if args.mock:
                    print("describe: OFFLINE SAMPLE (--mock) — this is the "
                          "canned Pathfinder spec, NOT generated from your "
                          "words; drop --mock to call Muse Spark",
                          file=sys.stderr)
                spec = describe_mock(args.text) if args.mock \
                    else describe_live(args.text)
            else:
                p.error("describe needs a TEXT argument, --photo IMAGE "
                        "or --document IMAGE")
            text = json.dumps(spec.to_dict(), indent=2)
            if args.out:
                Path(args.out).write_text(text + "\n")
                print(f"spec written to {args.out}")
            else:
                print(text)
            return _print_findings(spec)
        if args.cmd == "lookup":
            try:
                report = lookup_robot(args.identity)
                if args.json:
                    print(json.dumps(report_to_dict(report), indent=2))
                else:
                    print(format_report(report))
                if args.pull:
                    if report.best is None:
                        print("nothing to pull: no twin candidate found")
                        return 0
                    result = pull_candidate(report, Path(args.out_dir))
                    print(format_pull(result))
                return 0
            except LookupError as exc:
                print(f"lookup error: {exc}", file=sys.stderr)
                return 2
        if args.cmd == "spot":
            try:
                dossier = spot_robot(
                    photo_path=args.photo, identity=args.identity,
                    do_lookup=not args.no_lookup)
            except SpecError as exc:
                print(f"spot error: {exc}", file=sys.stderr)
                return 2
            if args.out:
                jpath, cpath = save_dossier(dossier, Path(args.out))
                print(f"dossier written to {jpath} and {cpath}")
            else:
                print(format_card(dossier))
            return 0
        if args.cmd == "site":
            try:
                written = build_site(Path(args.root))
            except CatalogError as exc:
                print(f"catalog error: {exc}", file=sys.stderr)
                return 2
            for w in written:
                print(f"wrote {w}")
            return 0
        if args.cmd == "catalog":
            try:
                cat = Catalog.load()
                dex = Robodex.load()
                if args.section == "robot":
                    if not args.query:
                        p.error("catalog robot needs a number or name")
                    r = dex.find(args.query)
                    print(json.dumps(r.to_dict(), indent=2) if args.json
                          else format_robot(r))
                elif args.section == "part":
                    if not args.query:
                        p.error("catalog part needs a name or id")
                    part = cat.find_part(args.query)
                    print(json.dumps(part.to_dict(), indent=2) if args.json
                          else format_part(part))
                elif args.json:
                    print(json.dumps(
                        {"robots": [r.to_dict() for r in dex.robots],
                         "parts_count": len(cat.parts),
                         "templates": sorted(cat.templates)}, indent=2))
                else:
                    print(format_catalog_summary(cat, dex))
                return 0
            except (CatalogError, OSError) as exc:
                print(f"catalog error: {exc}", file=sys.stderr)
                return 2
        if args.cmd == "simready":
            try:
                props = load_props()
                if args.json:
                    print(json.dumps(
                        {"dataset": "nvidia/simready-assets",
                         "license": "CC BY 4.0",
                         "props": [
                             {"id": p.id, "name": p.name,
                              "size_m": list(p.size_m),
                              "sdf_size_m": list(p.sdf_size),
                              "source_url": p.source_url}
                             for p in props]}, indent=2))
                else:
                    print("SimReady props (NVIDIA nvidia/simready-assets, "
                          "CC BY 4.0) — place them in a gate world with "
                          "run-gate --scene \"id@x,y[,yaw_deg]; ...\":")
                    for p in props:
                        sx, sy, sz = p.sdf_size
                        print(f"  {p.id:<8} {p.name} — gate box "
                              f"{sx:g} x {sy:g} x {sz:g} m "
                              f"(source: {p.source_url})")
                return 0
            except SimReadyError as exc:
                print(f"simready error: {exc}", file=sys.stderr)
                return 2
        if args.cmd == "import-list":
            try:
                list_text = Path(args.listfile).read_text()
            except OSError as exc:
                print(f"import error: cannot read list file "
                      f"{args.listfile}: {exc.strerror or exc}",
                      file=sys.stderr)
                return 2
            report = import_list(list_text)
            print(render_text(report), end="")
            if args.out:
                Path(args.out).write_text(
                    json.dumps(report, indent=2) + "\n")
                print(f"report written to {args.out}")
            return 0
        if args.cmd == "specimen":
            try:
                doc = build_specimen(
                    args.urdf, repo=args.repo, commit=args.commit,
                    package=args.package, robot_label=args.robot,
                    dex_id=args.dex, license_name=args.license,
                    retrieved=args.retrieved)
            except OSError as exc:
                print(f"specimen error: cannot read URDF file "
                      f"{args.urdf}: {exc.strerror or exc}",
                      file=sys.stderr)
                return 2
            except ET.ParseError as exc:
                print(f"specimen error: {args.urdf} is not "
                      f"well-formed XML: {exc}", file=sys.stderr)
                return 2
            text = json.dumps(doc, indent=2)
            if args.out:
                Path(args.out).write_text(text + "\n")
                print(f"specimen written to {args.out}")
            else:
                print(text)
            return 0
        if args.cmd == "new":
            if args.list:
                print(format_kind_list())
                return 0
            if not args.kind:
                print("new needs a kind id (or --list)", file=sys.stderr)
                return 2
            overrides = {}
            for pair in args.set:
                if "=" not in pair:
                    print(f"--set expects KEY=VALUE, got {pair!r}",
                          file=sys.stderr)
                    return 2
                k, v = pair.split("=", 1)
                overrides[k.strip()] = v.strip()
            try:
                result = resolve_kind(args.kind, overrides,
                                      size=args.size, name=args.name)
            except KindError as exc:
                print(f"kind error: {exc}", file=sys.stderr)
                return 2
            if result["type"] == "spec":
                payload = result["spec"]
                summary = (f"{result['label']} starter spec "
                           f"(gate pack: {result['gate_pack']}; "
                           f"reference: {result['reference']})")
            else:
                payload = {k: result[k] for k in
                           ("kind", "label", "gate_pack", "gate_note",
                            "reference", "name", "params", "bom_hints")}
                summary = (f"{result['label']} profile — CATALOGUE "
                           f"ONLY, no gate pack: {result['gate_note']}")
            if args.json:
                payload = {"kind": result["kind"],
                           "gate_pack": result["gate_pack"],
                           "warnings": result.get("warnings", []),
                           "extras": result.get("extras", {}),
                           **({"spec": payload} if result["type"] == "spec"
                              else {"profile": payload})}
            text = json.dumps(payload, indent=2)
            if args.out:
                Path(args.out).write_text(text + "\n")
                print(summary)
                print(f"written to {args.out}")
                for w in result.get("warnings", []):
                    print(f"  warning: {w}")
            else:
                print(text)
            return 0
        spec = _load_spec(args.spec)
        if args.cmd == "harness":
            try:
                rep = check_spec_data(
                    json.loads(Path(args.spec).read_text()))
            except HarnessError as exc:
                print(f"harness error: {exc}", file=sys.stderr)
                return 2
            rep.date = args.date or date.today().isoformat()
            doc = rep.to_dict()
            if args.out:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(doc, indent=2) + "\n")
                print(f"report written to {out}")
            if args.json:
                print(json.dumps(doc, indent=2))
            else:
                print(format_harness_report(rep))
            return 1 if harness_errors(rep) else 0
        if args.cmd == "stability":
            try:
                rep = check_spec(spec)
            except StabilityError as exc:
                print(f"stability error: {exc}", file=sys.stderr)
                return 2
            rep.date = args.date or date.today().isoformat()
            doc = rep.to_dict()
            if args.out:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(doc, indent=2) + "\n")
                print(f"report written to {out}")
            if args.json:
                print(json.dumps(doc, indent=2))
            else:
                print(format_stability_report(rep))
            return 0
        if args.cmd == "validate":
            return _print_findings(spec)
        if args.cmd == "rover":
            try:
                rep = check_rover(spec, slope_deg=args.slope_deg,
                                  step_m=args.step_m, terrain=args.terrain,
                                  speed_mps=args.speed,
                                  electronics_w=args.electronics_w,
                                  target_min=args.target_min)
            except ValueError as exc:
                print(f"rover error: {exc}", file=sys.stderr)
                return 2
            print(json.dumps(rep.to_dict(), indent=2) if args.json
                  else format_rover_report(rep))
            return 1 if rover_failed(rep) else 0
        if args.cmd == "fix":
            if args.mock:
                proposer, label = rules_proposer, "offline rules"
            else:
                proposer, label = live_proposer(chat_live), "muse spark"
            res = run_loop(spec, proposer, label=label,
                           include_warnings=args.warnings)
            if args.out and res.final_spec is not None:
                Path(args.out).write_text(
                    json.dumps(res.final_spec, indent=2) + "\n")
            print(json.dumps(res.to_dict(), indent=2) if args.json
                  else format_loop(res))
            if args.out:
                print(f"final spec written to {args.out}")
            return 0 if res.resolved else 1
        if args.cmd == "urdf":
            rc = _print_findings(spec)
            if rc:
                print("refusing to generate a twin from an invalid spec",
                      file=sys.stderr)
                return rc
            try:
                Path(args.out).parent.mkdir(parents=True, exist_ok=True)
                Path(args.out).write_text(generate_urdf(spec))
            except OSError as exc:
                print(f"urdf error: cannot write {args.out}: "
                      f"{exc.strerror or exc}", file=sys.stderr)
                return 2
            print(f"URDF written to {args.out}")
            return 0
        if args.cmd == "cad":
            rc = _print_findings(spec)
            if rc:
                print("refusing to generate CAD from an invalid spec",
                      file=sys.stderr)
                return rc
            out_dir = Path(args.out_dir) if args.out_dir else \
                Path("build/cad") / kit_slug(spec.name)
            if args.engine == "build123d":
                if args.stl:
                    print("--stl renders through OpenSCAD and only "
                          "applies to the openscad engine",
                          file=sys.stderr)
                    return 2
                from .cad_build123d import (Build123dUnavailableError,
                                            CadDimensionError,
                                            write_kit_build123d)
                try:
                    exports = write_kit_build123d(spec, out_dir)
                except (Build123dUnavailableError, CadDimensionError) as exc:
                    print(f"build123d CAD failed: {exc}", file=sys.stderr)
                    return 2
                except OSError as exc:
                    print(f"build123d CAD failed: cannot write to "
                          f"{out_dir}: {exc.strerror or exc}",
                          file=sys.stderr)
                    return 2
                if is_estimated(spec):
                    print("*** ESTIMATED kit — drafted from a photo; every "
                          "dimension is an estimate, not a measurement ***")
                print(f"build123d CAD kit for {spec.name} written to "
                      f"{out_dir}:")
                for exp in exports:
                    bbox = " x ".join(f"{v:g}" for v in exp.measured_bbox_mm)
                    print(f"  {exp.step_file} + {exp.glb_file} — "
                          f"{exp.info.name} x{exp.info.qty} "
                          f"(measured bbox {bbox} mm, spec-checked)")
                print("  build123d_manifest.json — spec dimensions vs "
                      "measured bounding boxes and volumes")
                return 0
            infos = write_kit(spec, out_dir)
            if is_estimated(spec):
                print("*** ESTIMATED kit — drafted from a photo; every "
                      "dimension is an estimate, not a measurement ***")
            print(f"CAD kit for {spec.name} written to {out_dir}:")
            for info in infos:
                print(f"  {info.filename} — {info.name} x{info.qty} "
                      f"({info.dims})")
            print(f"  assembly.scad — all parts positioned "
                  f"({len(infos)} part files)")
            print("  parts_index.md — parts list, print notes, assembly help")
            if args.stl:
                try:
                    rendered = render_stls(out_dir)
                except (subprocess.CalledProcessError, OSError) as exc:
                    print(f"STL render failed: {exc}", file=sys.stderr)
                    return 2
                if rendered is None:
                    print("STL rendering skipped: no openscad binary on "
                          "PATH (the .scad kit is the deliverable)")
                else:
                    for stl in rendered:
                        print(f"  rendered {stl} ({stl.stat().st_size} bytes)")
            return 0
        if args.cmd == "repair":
            try:
                report_doc = json.loads(Path(args.report).read_text())
            except OSError as exc:
                print(f"repair error: cannot read report file "
                      f"{args.report}: {exc.strerror or exc}",
                      file=sys.stderr)
                return 2
            except json.JSONDecodeError as exc:
                print(f"repair error: report is not valid JSON: {exc}",
                      file=sys.stderr)
                return 2
            proposal = propose_repairs(spec, report_doc)
            if not args.no_narrate:
                narrate(proposal)
            repaired = apply_repairs(spec, proposal)
            out = Path(args.out) if args.out else \
                Path(args.report).parent / "repaired-spec.json"
            out.write_text(json.dumps(repaired.to_dict(), indent=2) + "\n")
            md = render_proposal_md(proposal)
            (Path(args.report).parent / "repair-proposal.md").write_text(md)
            print(md, end="")
            print(f"repaired spec written to {out}")
            return 0 if proposal.actionable else 1
        if args.cmd == "run-gate":
            # Photo-derived dimensions are estimates, not a verified
            # physical model. Refuse before spawning Gazebo or writing a
            # gate verdict, even when deterministic checks have no ERROR.
            if spec_is_estimated(spec):
                print("refusing to run the gate on a photo draft with "
                      "ESTIMATED dimensions; measure and confirm the "
                      "robot before simulation", file=sys.stderr)
                return 2
            rc = _print_findings(spec)
            if rc:
                print("refusing to run the gate on an invalid spec",
                      file=sys.stderr)
                return rc
            def _judge(run_res: dict):
                try:
                    return judge_motion_run(run_res, args.turn_deg)
                except NoMotion as exc:
                    raise TwinError(str(exc)) from exc

            scene = None
            if args.scene:
                try:
                    scene = parse_scene(args.scene)
                except SimReadyError as exc:
                    print(f"simready error: {exc}", file=sys.stderr)
                    return 2
                print("scene: " + ", ".join(
                    f"{pl.prop_id}@({pl.x:g}, {pl.y:g})"
                    + (f" yaw {pl.yaw_deg:g}°" if pl.yaw_deg else "")
                    for pl in scene))
            res = run_motion_check(spec, Path(args.workdir),
                                   drive_m=args.drive_m, turn_deg=args.turn_deg,
                                   wheel_radius_scale=args.inject_wheel_scale,
                                   scene=scene,
                                   embedded=True if args.in_process else None)
            report = _judge(res)
            for c in report.checks:
                print(f"[{c.verdict}] {c.name}: reference {c.commanded}, "
                      f"measured {c.measured:.3f}, error {c.error} {c.unit}")
            for s_ in report.suspects:
                print(f"SUSPECT {s_['field']}: {s_['reason']}")
            print(f"GATE: {report.verdict}")
            gz_version = gazebo_version()
            print(f"gazebo: {gz_version} (simulated result, not a "
                  f"hardware test)")
            report_path = Path(args.workdir) / "gate-report.json"
            report_doc = {"spec": spec.name,
                          "measurements": res,
                          **report.to_dict(),
                          "provenance": run_provenance(
                              spec.to_dict(), gazebo_version=gz_version,
                              max_step_s=PHYSICS_MAX_STEP_S,
                              robotforge_version=__version__)}
            report_path.write_text(json.dumps(report_doc, indent=2) + "\n")
            print(f"report written to {report_path}")
            if args.repair and report.verdict == "FAIL":
                proposal = narrate(propose_repairs(spec, report_doc))
                md = render_proposal_md(proposal)
                (Path(args.workdir) / "repair-proposal.md").write_text(md)
                print(md, end="")
                if not proposal.actionable:
                    print("repair: no measured repair available — "
                          "stopping with the FAIL on record")
                    return 1
                repaired = apply_repairs(spec, proposal)
                rep_spec_path = Path(args.workdir) / "repaired-spec.json"
                rep_spec_path.write_text(
                    json.dumps(repaired.to_dict(), indent=2) + "\n")
                print(f"repair: re-running the gate on {rep_spec_path}")
                res2 = run_motion_check(repaired,
                                        Path(args.workdir) / "repaired",
                                        drive_m=args.drive_m,
                                        turn_deg=args.turn_deg)
                report2 = _judge(res2)
                for c in report2.checks:
                    print(f"[repaired {c.verdict}] {c.name}: reference "
                          f"{c.commanded}, measured {c.measured:.3f}, "
                          f"error {c.error} {c.unit}")
                print(f"GATE AFTER REPAIR: {report2.verdict}")
                doc2 = {"spec": repaired.name, "measurements": res2,
                        "repair_of": str(report_path), **report2.to_dict(),
                        "provenance": run_provenance(
                            repaired.to_dict(), gazebo_version=gz_version,
                            max_step_s=PHYSICS_MAX_STEP_S,
                            robotforge_version=__version__)}
                (Path(args.workdir) / "repaired"
                 / "gate-report.json").write_text(
                    json.dumps(doc2, indent=2) + "\n")
                return 0 if report2.verdict != "FAIL" else 1
            return 0 if report.verdict != "FAIL" else 1
    except (SpecError, TwinError) as exc:
        print(f"spec error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
