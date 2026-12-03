"""Print-in-place robot (/print/), from Daniel Dominguez's X post
(2026-12-02): "@BambulabGlobal P3C prints TPU joints right between the
rigid parts, so the robot comes off the bed ready to move. No screws,
no pins."

What is pinned here:

- lib/printInPlace.ts lays out rigid shells and TPU joints. Shells never
  overlap each other, every TPU block reaches into exactly the two shells
  it joins, and those ends are cut out of the shells (pockets), so the
  rigid and TPU volumes don't overlap.
- Every mesh is watertight: each edge is used once in each direction.
  The rigid volume equals the shell boxes minus their pockets.
- The checks fail what can't print (too big for the P3C bed, TPU under
  0.8 mm) and warn on PLA + TPU (poor bond) and soft 75A (needs the
  2.85 mm tool). Each check says where its rule came from.
- lib/printInPlace3mf.ts writes one object with two parts, filament 1
  for shells and 2 for TPU, in both 3MF core and Bambu's
  model_settings.config, so Bambu Studio's Beam interlocking can act.
- Wrench can open it: "open print in place".
"""
import io
import json
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web-next"
SRC = WEB / "src"
LIB = SRC / "lib/printInPlace.ts"
LIB3MF = SRC / "lib/printInPlace3mf.ts"
PAGE = (SRC / "components/print/PrintInPlace.tsx").read_text()
NAV = (SRC / "lib/nav.ts").read_text()

DRIVER = r"""
const path = require('path');
const dir = process.argv[2];
const p = require(path.join(dir, 'printInPlace.js'));
const z = require(path.join(dir, 'printInPlace3mf.js'));
function badEdges(m) {
  const e = new Map();
  for (let t = 0; t < m.triangles.length; t += 3)
    for (let k = 0; k < 3; k++) {
      const a = m.triangles[t + k], b = m.triangles[t + (k + 1) % 3];
      e.set(a + ',' + b, (e.get(a + ',' + b) || 0) + 1);
    }
  let bad = 0;
  for (const [k, c] of e) { const [a, b] = k.split(','); if (c !== 1 || e.get(b + ',' + a) !== 1) bad++; }
  return bad;
}
const designs = [{}, { heightMm: 80, jointGapMm: 10 }, { heightMm: 80, jointGapMm: 1, jointThickMm: 4 },
  { heightMm: 300, jointGapMm: 10, jointThickMm: 4 }, { heightMm: 240, jointThickMm: 0.8 }];
const out = { layouts: [] };
for (const d of designs) {
  const L = p.layoutRobot(d);
  const m = p.printMeshes(L);
  let shellOverlap = 0, pocketOverlap = 0, strayPocket = 0, wrongReach = 0;
  for (let i = 0; i < L.parts.length; i++)
    for (let j = i + 1; j < L.parts.length; j++)
      if (p.intersect(L.parts[i].box, L.parts[j].box)) shellOverlap++;
  for (const q of L.parts) {
    for (let i = 0; i < q.pockets.length; i++) {
      if (!p.intersect(q.box, q.pockets[i])) strayPocket++;
      for (let j = i + 1; j < q.pockets.length; j++) if (p.intersect(q.pockets[i], q.pockets[j])) pocketOverlap++;
    }
  }
  for (const j of L.joints) {
    const touched = L.parts.filter((q) => p.intersect(q.box, j.block)).map((q) => q.id).sort();
    if (JSON.stringify(touched) !== JSON.stringify([j.parent, j.child].sort())) wrongReach++;
  }
  let expected = 0;
  for (const q of L.parts) {
    const s = p.boxSize(q.box); expected += s[0] * s[1] * s[2];
    for (const k of q.pockets) { const t = p.boxSize(k); expected -= t[0] * t[1] * t[2]; }
  }
  out.layouts.push({
    design: d, parts: L.parts.length, joints: L.joints.length, size: L.size,
    ranges: L.joints.map((j) => j.rangeDeg),
    shellOverlap, pocketOverlap, strayPocket, wrongReach,
    bad: [badEdges(m.rigid), badEdges(m.flex)],
    vol: p.meshVolume(m.rigid), expected, flexVol: p.meshVolume(m.flex),
    minZ: Math.min(...m.rigid.vertices.filter((_, i) => i % 3 === 2), ...m.flex.vertices.filter((_, i) => i % 3 === 2)),
  });
}
const st = (d) => Object.fromEntries(p.printChecks(d).map((c) => [c.id, c.status]));
out.checks = {
  base: st({}), big: st({ heightMm: 300 }), thin: st({ jointThickMm: 0.6 }), mid: st({ jointThickMm: 1 }),
  pla: st({ rigid: 'PLA' }), soft: st({ flex: 'TPU 75A' }), tight: st({ heightMm: 80, jointGapMm: 1, jointThickMm: 4 }),
};
out.neck = [{}, { heightMm: 80 }].map((d) => {
  const L = p.layoutRobot(d);
  const head = L.parts.find((q) => q.id === 'head');
  const relief = head.pockets.filter((k) => k.max[2] >= head.box.max[2] - 1e-6);
  return { neck: L.joints.find((j) => j.id === 'neck').rangeDeg, knee: L.joints.find((j) => j.id === 'knee_l').rangeDeg,
           full: relief.length === 1 && Math.abs((relief[0].max[0] - relief[0].min[0]) - p.boxSize(head.box)[0]) < 1e-6 };
});
out.sources = p.printChecks({}).map((c) => c.source);
out.clamp = p.clampDesign({ heightMm: 9999, jointGapMm: -1, jointThickMm: NaN, rigid: 'ABS', flex: 'x' });
out.files = z.build3mfFiles({ rigid: 'PLA', flex: 'TPU 75A' });
out.zip = Buffer.from(z.build3mf({})).toString('base64');
out.name = z.fileName({ heightMm: 160 });
out.verdicts = [p.verdict([]), p.verdict([{ status: 'warn' }]), p.verdict([{ status: 'warn' }, { status: 'fail' }])];
console.log(JSON.stringify(out));
"""


def _run():
    node = shutil.which("node")
    tsc = WEB / "node_modules/.bin/tsc"
    if not node or not tsc.exists():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        build = tmp / "build"
        r = subprocess.run(
            [str(tsc), str(LIB), str(LIB3MF),
             "--module", "commonjs", "--target", "es2020",
             "--moduleResolution", "node", "--skipLibCheck", "--strict",
             "--outDir", str(build)],
            capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            raise AssertionError("tsc failed:\n" + r.stdout[-2000:] + r.stderr[-2000:])
        script = tmp / "drive.js"
        script.write_text(DRIVER)
        r = subprocess.run([node, str(script), str(build)], capture_output=True, text=True, timeout=300,
                           env={"NODE_PATH": str(WEB / "node_modules"), "PATH": "/usr/bin:/bin"})
        if r.returncode != 0:
            raise AssertionError("driver failed:\n" + r.stderr[-2000:])
        return json.loads(r.stdout)


_OUT = None


def out():
    global _OUT
    if _OUT is None:
        _OUT = _run() or {}
    return _OUT


def test_layout_is_clean_and_watertight():
    o = out()
    if not o:
        return  # no node/tsc here; the source pins below still hold
    for L in o["layouts"]:
        d = L["design"]
        assert L["parts"] == 10 and L["joints"] == 9, d
        assert L["shellOverlap"] == 0, d
        assert L["pocketOverlap"] == 0 and L["strayPocket"] == 0, d
        assert L["wrongReach"] == 0, d  # each TPU block joins exactly its two shells
        assert L["bad"] == [0, 0], d  # closed meshes, consistent winding
        assert abs(L["vol"] - L["expected"]) < 1, d
        assert L["vol"] > 0 and L["flexVol"] > 0, d
        assert L["minZ"] == 0, d  # lying on the bed
        assert all(0 < r < 180 for r in L["ranges"]), d


def test_neck_range_is_honest():
    o = out()
    if not o:
        return
    base, tiny = o["neck"]
    # Default: the relief spans the whole head, so the neck folds as far as the knee.
    assert base["full"] and base["neck"] == base["knee"]
    # Too small to cut the full width: the uncut strips limit the range, and it says so.
    assert not tiny["full"] and tiny["neck"] < tiny["knee"]


def test_checks_catch_what_cannot_print():
    o = out()
    if not o:
        return
    c = o["checks"]
    assert set(c["base"].values()) == {"pass"}
    assert c["big"]["bed"] == "fail"
    assert c["thin"]["thickness"] == "fail" and c["mid"]["thickness"] == "warn"
    assert c["pla"]["bond"] == "warn"
    assert c["soft"]["tool"] == "warn"
    assert c["tight"]["range"] == "warn"
    assert all(s for s in o["sources"])
    assert o["verdicts"] == ["pass", "warn", "fail"]
    cl = o["clamp"]
    assert cl["heightMm"] == 300 and cl["jointGapMm"] == 1 and cl["jointThickMm"] == 1.4
    assert cl["rigid"] == "PETG" and cl["flex"] == "TPU 95A"


def test_3mf_is_one_object_two_filaments():
    o = out()
    if not o:
        return
    import base64
    z = zipfile.ZipFile(io.BytesIO(base64.b64decode(o["zip"])))
    names = set(z.namelist())
    assert {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model", "Metadata/model_settings.config"} <= names
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    model = ET.fromstring(z.read("3D/3dmodel.model"))
    objs = {o_.get("id"): o_ for o_ in model.findall("m:resources/m:object", ns)}
    assert set(objs) == {"1", "2", "3"}
    comps = [c.get("objectid") for c in objs["3"].findall("m:components/m:component", ns)]
    assert comps == ["1", "2"]
    for oid in ["1", "2"]:
        tris = objs[oid].findall("m:mesh/m:triangles/m:triangle", ns)
        verts = objs[oid].findall("m:mesh/m:vertices/m:vertex", ns)
        assert tris and verts
        assert max(int(t.get(k)) for t in tris for k in ("v1", "v2", "v3")) < len(verts)
    items = model.findall("m:build/m:item", ns)
    assert len(items) == 1 and items[0].get("objectid") == "3"
    cfg = ET.fromstring(z.read("Metadata/model_settings.config"))
    parts = {p.get("id"): {m.get("key"): m.get("value") for m in p.findall("metadata")} for p in cfg.find("object").findall("part")}
    assert parts["1"]["extruder"] == "1" and parts["2"]["extruder"] == "2"
    # Material names follow the design.
    files = o["files"]
    assert 'name="PLA"' in files["3D/3dmodel.model"] and 'name="TPU 75A"' in files["3D/3dmodel.model"]
    assert o["name"] == "robotforge-print-in-place-160mm.3mf"


def test_page_and_nav():
    assert "build3mf(d)" in PAGE and "Download 3MF" in PAGE
    assert "disabled={v === 'fail'}" in PAGE  # no download of a design that fails a check
    assert "dominguezdaniel" in (SRC / "lib/printInPlace.ts").read_text()
    assert "route: '/print/'" in NAV and "'print in place'" in NAV
    assert (SRC / "app/print/page.tsx").exists()
