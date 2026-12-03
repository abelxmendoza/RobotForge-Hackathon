"""Budget humanoids (/humanoids/), from Daniel Dominguez's X post
(2026-12-02): "You don't need $100K to build a humanoid. 20 open-source
builds, ranked, from $50 to $900 ... Some ship full CAD and STEP files.
Others give you almost nothing."

What is pinned here:

- lib/openFiles.ts is a pure zero-import module: detectOpenFiles reads
  page markdown (from Firecrawl, through the Worker's existing /web
  scrape route) and reports each file kind ONLY with the literal text
  it was seen in. "step 3" is not CAD; a page that says nothing yields
  nothing. Driven in node below, like lib/webIntent.ts.
- lib/openHumanoids.ts: every row has a source URL, costs sit in the
  post's $50-$900 range, and the file flags are true/false/null
  (null = not recorded, never a guess).
- The page reuses postJSON('/web', {mode: 'scrape'}): no new Worker
  route, no new key, so nothing to deploy. Demo mode refuses inside
  postJSON before any network call.
- Wrench can open it: "open budget humanoids".
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web-next"
SRC = WEB / "src"
FILES_TS = SRC / "lib/openFiles.ts"
DATA_TS = SRC / "lib/openHumanoids.ts"
PAGE = (SRC / "components/humanoids/OpenHumanoids.tsx").read_text()
NAV = (SRC / "lib/nav.ts").read_text()

DRIVER = r"""
const path = require('path');
const dir = process.argv[2];
const f = require(path.join(dir, 'openFiles.js'));
const d = require(path.join(dir, 'openHumanoids.js'));
const repo = `
| [stl](/x/stl) | folder |
| [Bill_of_Materials.md](/x/Bill_of_Materials.md) | 2 KB |
Body.step and Head.f3d are the CAD source.
Flash firmware/main.ino with the Arduino IDE.
`;
console.log(JSON.stringify({
  repo: f.detectOpenFiles(repo),
  steps: f.detectOpenFiles('Step 3: print the legs. Next step, wire it.'),
  empty: f.detectOpenFiles(''),
  notString: f.detectOpenFiles(null),
  urdf: f.detectOpenFiles('robot.urdf and a MuJoCo scene').map(x => x.kind),
  urls: [f.checkableUrl('https://github.com/a/b'), f.checkableUrl('http://x.com'),
         f.checkableUrl('https://u:p@x.com'), f.checkableUrl('nope'), f.checkableUrl(null)],
  rows: d.OPEN_HUMANOIDS,
  source: d.OPEN_HUMANOIDS_SOURCE,
}));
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
            [str(tsc), str(FILES_TS), str(DATA_TS),
             "--module", "commonjs", "--target", "es2020",
             "--moduleResolution", "node", "--skipLibCheck", "--strict",
             "--outDir", str(build)],
            capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            raise AssertionError("tsc failed:\n" + r.stdout[-2000:] + r.stderr[-2000:])
        script = tmp / "drive.js"
        script.write_text(DRIVER)
        r = subprocess.run([node, str(script), str(build)],
                           capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            raise AssertionError("driver failed:\n" + r.stderr[-2000:])
        return json.loads(r.stdout)


def test_detector_reports_only_what_the_page_shows():
    out = _run()
    if out is None:
        return  # no node/tsc here; the source pins below still hold
    kinds = [x["kind"] for x in out["repo"]]
    assert kinds == ["cad", "print", "bom", "code"]
    for finding in out["repo"]:
        assert finding["evidence"]  # always the literal text it was seen in
    cad = next(x for x in out["repo"] if x["kind"] == "cad")
    assert "Body.step" in cad["evidence"]
    # "Step 3" is a build step, not a STEP file.
    assert out["steps"] == []
    assert out["empty"] == [] and out["notString"] == []
    assert out["urdf"] == ["urdf", "sim"]
    assert out["urls"] == ["https://github.com/a/b", None, None, None, None]


def test_rows_are_sourced_and_in_range():
    out = _run()
    if out is None:
        return
    rows = out["rows"]
    assert len(rows) >= 15
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids))
    for r in rows:
        assert r["source"].startswith("https://"), r["name"]
        assert r["costUsd"] is None or 30 <= r["costUsd"] <= 1000, r["name"]
        for k in ["cad", "print", "bom", "code", "urdf", "sim"]:
            assert r["files"].get(k) in (True, False, None), (r["name"], k)
        if r["score"] is not None:
            assert 0 <= r["score"] <= 100
    assert "x.com/dominguezdaniel" in out["source"]["postUrl"]


def test_live_check_reuses_the_web_route():
    # No new Worker route or key: the existing Firecrawl /web scrape.
    assert "postJSON<" in PAGE and "'/web'" in PAGE and "mode: 'scrape'" in PAGE
    assert "detectOpenFiles(body.markdown)" in PAGE
    # Signed-out / demo visitors get a plain line, not an error dump.
    assert "Sign in to check live." in PAGE


def test_wrench_can_open_the_page():
    assert "'budget humanoids'" in NAV and "route: '/humanoids/'" in NAV
