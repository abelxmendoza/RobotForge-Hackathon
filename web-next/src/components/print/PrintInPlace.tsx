'use client';
/* Print-in-place robot (/print/): a posable robot with rigid shells and
 * soft TPU joints that prints as one job on a tool-changing printer
 * (Bambu Lab P3C) and comes off the bed ready to move. No screws, no
 * pins. Size it, see the checks, bend it in 3D, download a 3MF that
 * Bambu Studio opens with filament 1 = shells and filament 2 = TPU.
 * Layout, checks and meshes: lib/printInPlace.ts. 3MF: lib/printInPlace3mf.ts. */
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  DEFAULT_DESIGN, LIMITS, P3C, PRINT_SOURCES, layoutRobot, printChecks, solidMesh, verdict,
  type CheckStatus, type FlexMaterial, type PrintDesign, type PrintLayout, type RigidMaterial,
} from '@/lib/printInPlace';
import { FLEX_COLOR, RIGID_COLOR, build3mf, fileName } from '@/lib/printInPlace3mf';
import './print.css';

const ICON: Record<CheckStatus, string> = { pass: '✓', warn: '!', fail: '✕' };
const VERDICT: Record<CheckStatus, string> = { pass: 'Ready to print', warn: 'Prints, with a note', fail: 'Fix before printing' };

/* Which way each joint folds when the robot sits: knees fold back
 * (toward the TPU side), the rest fold forward or out. */
function foldSign(id: string, childBelow: boolean): number {
  if (id.startsWith('shoulder_')) return id.endsWith('_r') ? 1 : -1;
  const s = childBelow ? -1 : 1;
  return id.startsWith('knee_') ? -s : s;
}

function Viewer({ layout, bend }: { layout: PrintLayout; bend: number }) {
  const host = useRef<HTMLDivElement>(null);
  const pose = useRef<(b: number) => void>(() => {});
  const bendNow = useRef(bend);
  bendNow.current = bend;
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let disposed = false, cleanup = () => {};
    setFailed(false);
    (async () => {
      const THREE = await import('three');
      const { OrbitControls } = await import('three/addons/controls/OrbitControls.js');
      if (disposed || !host.current) return;
      const el = host.current;
      let renderer: import('three').WebGLRenderer;
      try { renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true }); } catch { setFailed(true); return; }
      renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
      el.appendChild(renderer.domElement);
      const scene = new THREE.Scene(); scene.background = new THREE.Color(0x0b1520);
      const [sx, sy, sz] = layout.size;
      const camera = new THREE.PerspectiveCamera(35, 1, 1, 5000);
      const controls = new OrbitControls(camera, renderer.domElement); controls.enableDamping = true;
      const light = new THREE.DirectionalLight(0xffffff, 2.2); light.position.set(200, 300, 400);
      scene.add(light, new THREE.HemisphereLight(0xe2f7ff, 0x3a4652, 1.6));
      const grid = new THREE.GridHelper(Math.max(sx, sy) * 1.6, 16, 0x3f5a6b, 0x223240); grid.position.y = -1; scene.add(grid);
      const rigidMat = new THREE.MeshStandardMaterial({ color: RIGID_COLOR, roughness: 0.55 });
      const flexMat = new THREE.MeshStandardMaterial({ color: FLEX_COLOR, roughness: 0.8 });
      const toGeo = (m: { vertices: number[]; triangles: number[] }) => {
        const g = new THREE.BufferGeometry();
        g.setAttribute('position', new THREE.Float32BufferAttribute(m.vertices, 3));
        g.setIndex(m.triangles);
        const flat = g.toNonIndexed(); flat.computeVertexNormals(); g.dispose();
        return flat;
      };
      const meshes = new Map<string, import('three').Mesh>();
      for (const p of layout.parts) {
        const m = new THREE.Mesh(toGeo(solidMesh(p.box, p.pockets)), rigidMat);
        m.matrixAutoUpdate = false; scene.add(m); meshes.set(p.id, m);
      }
      const blocks = new Map<string, import('three').Mesh>();
      for (const j of layout.joints) {
        const m = new THREE.Mesh(toGeo(solidMesh(j.block)), flexMat);
        m.matrixAutoUpdate = false; scene.add(m); blocks.set(j.id, m);
      }
      const yLift = -Math.min(...layout.parts.map((p) => p.box.min[1]));
      pose.current = (b: number) => {
        const world = new Map<string, import('three').Matrix4>();
        const lift = new THREE.Matrix4().makeTranslation(0, yLift, 0);
        const about = (j: (typeof layout.joints)[number], angle: number) => {
          const [px, py, pz] = j.pivot;
          const r = j.axis === 'x' ? new THREE.Matrix4().makeRotationX(angle) : new THREE.Matrix4().makeRotationZ(angle);
          return new THREE.Matrix4().makeTranslation(px, py, pz).multiply(r).multiply(new THREE.Matrix4().makeTranslation(-px, -py, -pz));
        };
        const solve = (id: string): import('three').Matrix4 => {
          const hit = world.get(id); if (hit) return hit;
          const p = layout.parts.find((x) => x.id === id)!;
          let m = lift.clone();
          if (p.parent && p.joint) {
            const j = layout.joints.find((x) => x.id === p.joint)!;
            const below = (p.box.min[1] + p.box.max[1]) / 2 < j.pivot[1];
            const a = foldSign(j.id, below) * b * (j.rangeDeg * Math.PI) / 180;
            m = solve(p.parent).clone().multiply(about(j, a));
            blocks.get(j.id)!.matrix.copy(solve(p.parent).clone().multiply(about(j, a / 2)));
          }
          world.set(id, m); meshes.get(id)!.matrix.copy(m);
          return m;
        };
        for (const p of layout.parts) solve(p.id);
      };
      pose.current(bendNow.current);
      const size = Math.max(sx, sy, sz);
      camera.position.set(size * 1.1, sy * 0.75, size * 1.9); controls.target.set(0, sy / 2, 0); controls.update();
      const resize = () => { const w = el.clientWidth, h = el.clientHeight; renderer.setSize(w, h); camera.aspect = w / Math.max(h, 1); camera.updateProjectionMatrix(); };
      const observer = new ResizeObserver(resize); observer.observe(el); resize();
      let raf = 0;
      const tick = () => { raf = requestAnimationFrame(tick); controls.update(); renderer.render(scene, camera); };
      tick();
      cleanup = () => {
        cancelAnimationFrame(raf); observer.disconnect(); controls.dispose();
        scene.traverse((o) => { (o as import('three').Mesh).geometry?.dispose(); });
        rigidMat.dispose(); flexMat.dispose(); renderer.dispose(); renderer.domElement.remove();
      };
    })().catch(() => { if (!disposed) setFailed(true); });
    return () => { disposed = true; cleanup(); pose.current = () => {}; };
  }, [layout]);

  useEffect(() => { pose.current(bend); }, [bend, layout]);

  return (
    <div className="pip-view" ref={host} aria-label="3D view of the robot. Drag to turn it.">
      {failed && <p className="pip-nogl">3D view needs WebGL.</p>}
    </div>
  );
}

function Slider({ label, unit, k, d, set }: { label: string; unit: string; k: keyof typeof LIMITS; d: PrintDesign; set: (p: Partial<PrintDesign>) => void }) {
  const l = LIMITS[k];
  return (
    <label className="pip-field">
      <span>{label} <b>{d[k]} {unit}</b></span>
      <input type="range" min={l.min} max={l.max} step={l.step} value={d[k]}
        onChange={(e) => set({ [k]: Number(e.target.value) } as Partial<PrintDesign>)} />
    </label>
  );
}

function Pick<T extends string>({ label, value, options, onPick }: { label: string; value: T; options: T[]; onPick: (v: T) => void }) {
  return (
    <div className="pip-field">
      <span>{label}</span>
      <div className="pip-seg" role="group" aria-label={label}>
        {options.map((o) => (
          <button key={o} type="button" className="btn btn-sm" aria-pressed={value === o} onClick={() => onPick(o)}>{o}</button>
        ))}
      </div>
    </div>
  );
}

export default function PrintInPlace() {
  const [d, setD] = useState<PrintDesign>(DEFAULT_DESIGN);
  const [bend, setBend] = useState(0);
  const [showSources, setShowSources] = useState(false);
  const set = (p: Partial<PrintDesign>) => setD((x) => ({ ...x, ...p }));
  const shape = { heightMm: d.heightMm, jointGapMm: d.jointGapMm, jointThickMm: d.jointThickMm };
  const layout = useMemo(() => layoutRobot(shape), [shape.heightMm, shape.jointGapMm, shape.jointThickMm]); // eslint-disable-line react-hooks/exhaustive-deps
  const checks = useMemo(() => printChecks(d, layout), [d, layout]);
  const v = verdict(checks);

  const download = () => {
    const bytes = build3mf(d);
    const url = URL.createObjectURL(new Blob([bytes as BlobPart], { type: 'model/3mf' }));
    const a = document.createElement('a'); a.href = url; a.download = fileName(d); a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="pip">
      <div className="page-head">
        <div>
          <h1>Print-in-place robot</h1>
          <p className="lede">Rigid shells, soft TPU joints, one print. It comes off the bed ready to move. No screws, no pins.</p>
        </div>
      </div>

      <div className="pip-grid">
        <section className="pip-stage">
          <label className="pip-field pip-bend">
            <span>Bend the joints</span>
            <input type="range" min={0} max={1} step={0.01} value={bend} onChange={(e) => setBend(Number(e.target.value))} />
          </label>
          <Viewer layout={layout} bend={bend} />
          <p className="pip-key"><i style={{ background: RIGID_COLOR }} /> {d.rigid} shell <i style={{ background: FLEX_COLOR }} /> {d.flex} joint</p>
        </section>

        <section className="pip-side">
          <Slider label="Height" unit="mm" k="heightMm" d={d} set={set} />
          <Slider label="Joint gap" unit="mm" k="jointGapMm" d={d} set={set} />
          <Slider label="TPU thickness" unit="mm" k="jointThickMm" d={d} set={set} />
          <Pick<RigidMaterial> label="Shell" value={d.rigid} options={['PETG', 'PLA']} onPick={(rigid) => set({ rigid })} />
          <Pick<FlexMaterial> label="Joints" value={d.flex} options={['TPU 95A', 'TPU 75A']} onPick={(flex) => set({ flex })} />

          <div className={'pip-verdict ' + v} role="status">{VERDICT[v]}</div>
          <ul className="pip-checks">
            {checks.map((c) => (
              <li key={c.id} className={c.status}>
                <span className="pip-icon" aria-hidden>{ICON[c.status]}</span>
                <span><b>{c.label}</b> {c.detail}</span>
              </li>
            ))}
          </ul>
          <p className="pip-stats">{layout.parts.length} shells · {layout.joints.length} TPU joints · 0 screws</p>
          <button type="button" className="btn btn-primary" disabled={v === 'fail'} onClick={download}>Download 3MF</button>
          <p className="pip-note">For {P3C.name}. Filament 1: {d.rigid}. Filament 2: {d.flex}.</p>
        </section>
      </div>

      <p className="pip-foot">
        Idea from <a href={PRINT_SOURCES.post} target="_blank" rel="noreferrer">Daniel Dominguez</a>.{' '}
        <button type="button" className="pip-link" aria-expanded={showSources} onClick={() => setShowSources((s) => !s)}>ⓘ Sources</button>
      </p>
      {showSources && (
        <ul className="pip-sources">
          {checks.map((c) => (
            <li key={c.id}>{c.label}: {c.source.startsWith('https://') ? <a href={c.source} target="_blank" rel="noreferrer">{new URL(c.source).hostname}</a> : c.source}</li>
          ))}
          <li>Printer: <a href={PRINT_SOURCES.p3c} target="_blank" rel="noreferrer">Bambu Lab</a>, <a href={PRINT_SOURCES.specs} target="_blank" rel="noreferrer">3D Printing Industry</a></li>
          <li>Not printed yet. The 3MF is a starting point: slice, look at the preview, then print.</li>
        </ul>
      )}
    </div>
  );
}
