/* Print-in-place robot (/print/), from Daniel Dominguez's X post
 * (2026-12-02): "@BambulabGlobal P3C prints TPU joints right between the
 * rigid parts, so the robot comes off the bed ready to move. No screws,
 * no pins."
 *
 * This module is pure and has no imports. It lays out a small posable
 * robot whose joints are soft TPU blocks printed in place between rigid
 * shells, runs the print checks on it, and builds watertight meshes for
 * the 3MF export (lib/printInPlace3mf.ts).
 *
 * Every rule below names where it came from (PRINT_SOURCES). Where a
 * number is a geometry estimate (the bend range), it says so.
 *
 * Axes: x = right, y = up the robot, z = out of its chest. The robot
 * prints lying on its back, so z is the print height. All lengths mm. */

export type RigidMaterial = 'PETG' | 'PLA';
export type FlexMaterial = 'TPU 95A' | 'TPU 75A';

export interface PrintDesign {
  heightMm: number;      // whole robot, head to feet
  jointGapMm: number;    // bare TPU between two rigid parts
  jointThickMm: number;  // TPU thickness in the bend direction
  rigid: RigidMaterial;
  flex: FlexMaterial;
}

export const DEFAULT_DESIGN: PrintDesign = {
  heightMm: 160, jointGapMm: 4, jointThickMm: 1.4, rigid: 'PETG', flex: 'TPU 95A',
};

export const LIMITS = {
  heightMm: { min: 80, max: 300, step: 5 },
  jointGapMm: { min: 1, max: 10, step: 0.5 },
  jointThickMm: { min: 0.4, max: 4, step: 0.1 },
} as const;

/* Bambu Lab P3C, from Bambu Lab's launch post and 3D Printing Industry's
 * spec table (both 2026-11-24/25). */
export const P3C = {
  name: 'Bambu Lab P3C',
  bedMm: [256, 256, 260] as const,
  priceUsd: 1149,
  toolSlots: 7,
  swapSeconds: 6,
};

export const PRINT_SOURCES = {
  post: 'https://x.com/dominguezdaniel/status/2128154726671990904',
  p3c: 'https://blog.bambulab.com/bambu-lab-p3c-brings-home-its-h3c-technology-at-half-the-price/',
  specs: 'https://3dprintingindustry.com/news/bambu-lab-p3c-technical-specifications-and-pricing-257229/',
  interlock: 'https://wiki.bambulab.com/en/software/bambu-studio/beam-interlocking',
  hinge: 'https://zbotic.in/wearable-3d-printed-parts-flexible-hinge-design-with-tpu/',
} as const;

/* TPU in a flex joint: under 0.8 mm tears, 1.2–1.6 mm lasts (zbotic). */
export const TPU_MIN_MM = 0.8;
export const TPU_GOOD_MM = 1.2;
/* How far each TPU block reaches into its rigid parts. Bambu Studio's
 * beam interlocking defaults to a depth of 2; we leave room past it. */
export const EMBED_MM = 3;

export type Vec3 = [number, number, number];
export interface Box { min: Vec3; max: Vec3 }

export interface RigidPart {
  id: string;
  name: string;
  box: Box;                // outer shell
  pockets: Box[];          // where TPU blocks sit inside it
  parent: string | null;   // for posing
  joint: string | null;    // the joint linking it to its parent
}

export interface FlexJoint {
  id: string;
  name: string;
  parent: string;
  child: string;
  block: Box;              // the TPU, gap plus EMBED_MM into each side
  pivot: Vec3;             // centre of the bare TPU
  axis: 'x' | 'z';         // what the child turns about
  rangeDeg: number;        // about how far it bends before shells touch
}

export interface PrintLayout {
  parts: RigidPart[];
  joints: FlexJoint[];
  size: Vec3;              // overall robot size, x y z
  depthMm: number;         // rigid shell depth (print height)
}

const r2 = (n: number) => Math.round(n * 100) / 100;
const box = (cx: number, cy: number, cz: number, sx: number, sy: number, sz: number): Box => ({
  min: [r2(cx - sx / 2), r2(cy - sy / 2), r2(cz - sz / 2)],
  max: [r2(cx + sx / 2), r2(cy + sy / 2), r2(cz + sz / 2)],
});
export const boxSize = (b: Box): Vec3 => [b.max[0] - b.min[0], b.max[1] - b.min[1], b.max[2] - b.min[2]];

export function clampDesign(d: Partial<PrintDesign>): PrintDesign {
  const num = (v: unknown, k: keyof typeof LIMITS) => {
    const n = typeof v === 'number' && Number.isFinite(v) ? v : DEFAULT_DESIGN[k];
    return Math.min(LIMITS[k].max, Math.max(LIMITS[k].min, n));
  };
  return {
    heightMm: num(d.heightMm, 'heightMm'),
    jointGapMm: num(d.jointGapMm, 'jointGapMm'),
    jointThickMm: num(d.jointThickMm, 'jointThickMm'),
    rigid: d.rigid === 'PLA' ? 'PLA' : 'PETG',
    flex: d.flex === 'TPU 75A' ? 'TPU 75A' : 'TPU 95A',
  };
}

/* Two shells joined by a TPU strip, with a gap g between them, turn
 * about the middle of the strip. A corner a distance h out from the
 * strip (across the bend) and s along it from the pivot meets its twin
 * when each shell has turned by atan(s / h). A geometry estimate, not a
 * test result. */
export function bendRangeDeg(halfGapMm: number, reachMm: number): number {
  if (!(halfGapMm > 0) || !(reachMm > 0)) return 0;
  return Math.round((2 * Math.atan(halfGapMm / reachMm) * 180) / Math.PI);
}

/* Shell left above the TPU at a joint, and how far back from the joint
 * the front of each shell is cut away so the joint can fold. */
export const NECK_WALL_MM = 2;
export const NOTCH_OF_DEPTH = 0.5;

export function layoutRobot(input: Partial<PrintDesign> = {}): PrintLayout {
  const d = clampDesign(input);
  const g = d.jointGapMm;
  const t = d.jointThickMm;
  // Head 3u + torso 5u + thigh 3.2u + shin 3.2u, plus three gaps, = height.
  const u = (d.heightMm - 3 * g) / 14.4;
  const D = r2(2.6 * u);                       // shell depth = print height
  const shinH = 3.2 * u, thighH = 3.2 * u, torsoH = 5 * u, headH = 3 * u;
  const legW = 1.8 * u, legX = 1.3 * u, torsoW = 5 * u, headW = 4 * u;
  const armW = 1.4 * u, upperH = 3 * u, foreH = 2.8 * u;
  const armX = torsoW / 2 + g + armW / 2;

  const yShin = shinH / 2;
  const yThigh = shinH + g + thighH / 2;
  const yTorso = shinH + g + thighH + g + torsoH / 2;
  const yHead = shinH + g + thighH + g + torsoH + g + headH / 2;
  const upperTop = yTorso + torsoH / 2 - 0.3 * u;
  const yUpper = upperTop - upperH / 2;
  const yFore = upperTop - upperH - g - foreH / 2;

  const parts: RigidPart[] = [];
  const add = (id: string, name: string, b: Box, parent: string | null, joint: string | null) =>
    parts.push({ id, name, box: b, pockets: [], parent, joint });
  add('torso', 'Torso', box(0, yTorso, 0, torsoW, torsoH, D), null, null);
  add('head', 'Head', box(0, yHead, 0, headW, headH, D), 'torso', 'neck');
  for (const [s, sx] of [['l', -1], ['r', 1]] as const) {
    const side = s === 'l' ? 'Left' : 'Right';
    add(`upper_${s}`, `${side} upper arm`, box(sx * armX, yUpper, 0, armW, upperH, D), 'torso', `shoulder_${s}`);
    add(`fore_${s}`, `${side} forearm`, box(sx * armX, yFore, 0, armW, foreH, D), `upper_${s}`, `elbow_${s}`);
    add(`thigh_${s}`, `${side} thigh`, box(sx * legX, yThigh, 0, legW, thighH, D), 'torso', `hip_${s}`);
    add(`shin_${s}`, `${side} shin`, box(sx * legX, yShin, 0, legW, shinH, D), `thigh_${s}`, `knee_${s}`);
  }
  const part = (id: string) => parts.find((p) => p.id === id)!;

  const joints: FlexJoint[] = [];
  // The TPU lies on the bed (back of the robot), so nothing bridges and
  // no supports are needed. Above it, each shell keeps a thin neck and
  // its front is cut away for NOTCH_OF_DEPTH × depth, so it folds forward.
  const zBed = -D / 2;
  const neck = t + NECK_WALL_MM;
  const notch = NOTCH_OF_DEPTH * D;
  const notches: { part: string; pocket: Box }[] = [];
  const forward = Math.min(
    bendRangeDeg(g / 2, neck - t / 2),            // the necks meet
    bendRangeDeg(g / 2 + notch, D - t / 2),       // the full shells meet
  );
  // Up-down joints: TPU strip runs along y, thin in z, folds about x.
  const vertical = (id: string, name: string, upper: string, lower: string, child: string, notchW: number) => {
    const a = part(upper), b = part(lower);
    const w = r2(0.5 * Math.min(boxSize(a.box)[0], boxSize(b.box)[0]));
    const cx = (b.box.min[0] + b.box.max[0]) / 2;
    const y0 = b.box.max[1], y1 = a.box.min[1];
    const blk: Box = { min: [r2(cx - w / 2), r2(y0 - EMBED_MM), r2(zBed)], max: [r2(cx + w / 2), r2(y1 + EMBED_MM), r2(zBed + t)] };
    const nx0 = r2(cx - notchW / 2), nx1 = r2(cx + notchW / 2);
    notches.push(
      { part: lower, pocket: { min: [nx0, r2(y0 - notch), r2(zBed + neck)], max: [nx1, r2(y0), r2(D / 2)] } },
      { part: upper, pocket: { min: [nx0, r2(y1), r2(zBed + neck)], max: [nx1, r2(y1 + notch), r2(D / 2)] } },
    );
    // If the relief is narrower than where the shells meet, the uncut
    // full-depth strips beside it touch first.
    const contact = Math.min(boxSize(a.box)[0], boxSize(b.box)[0]);
    const range = notchW < contact - 0.05 ? Math.min(forward, bendRangeDeg(g / 2, D - t / 2)) : forward;
    joints.push({ id, name, parent: child === upper ? lower : upper, child, block: blk, pivot: [r2(cx), r2((y0 + y1) / 2), r2(zBed + t / 2)], axis: 'x', rangeDeg: range });
  };
  // The neck relief spans the whole head, unless that would run into the
  // shoulder TPU in the torso (very small robots); then the range says so.
  vertical('neck', 'Neck', 'head', 'torso', 'head', Math.min(headW, torsoW - 2 * (EMBED_MM + 0.5)));
  for (const [s, sx] of [['l', -1], ['r', 1]] as const) {
    const side = s === 'l' ? 'Left' : 'Right';
    vertical(`elbow_${s}`, `${side} elbow`, `upper_${s}`, `fore_${s}`, `fore_${s}`, armW);
    vertical(`hip_${s}`, `${side} hip`, 'torso', `thigh_${s}`, `thigh_${s}`, legW);
    vertical(`knee_${s}`, `${side} knee`, `thigh_${s}`, `shin_${s}`, `shin_${s}`, legW);
    // Shoulder: a TPU wall across the gap at the top of the arm, thin in
    // y and standing on the bed, so the arm swings out sideways (about z).
    const arm = part(`upper_${s}`);
    const xa = sx < 0 ? arm.box.max[0] : torsoW / 2;
    const xb = sx < 0 ? -torsoW / 2 : arm.box.min[0];
    const cy = arm.box.max[1] - t / 2 - NECK_WALL_MM;
    const blk: Box = {
      min: [r2(xa - EMBED_MM), r2(cy - t / 2), r2(zBed)],
      max: [r2(xb + EMBED_MM), r2(cy + t / 2), r2(zBed + D / 2)],
    };
    joints.push({
      id: `shoulder_${s}`, name: `${side} shoulder`, parent: 'torso', child: `upper_${s}`, block: blk,
      pivot: [r2((xa + xb) / 2), r2(cy), 0], axis: 'z', rangeDeg: bendRangeDeg(g / 2, NECK_WALL_MM + t / 2),
    });
  }
  // Cut each TPU block's ends out of the shells it reaches into.
  for (const j of joints) {
    for (const p of [part(j.parent), part(j.child)]) {
      const inter = intersect(p.box, j.block);
      if (inter) p.pockets.push(inter);
    }
  }
  for (const n of notches) {
    const inside = intersect(part(n.part).box, n.pocket);
    if (inside) part(n.part).pockets.push(inside);
  }
  const all = [...parts.map((p) => p.box), ...joints.map((j) => j.block)];
  const lo = [0, 1, 2].map((i) => Math.min(...all.map((b) => b.min[i])));
  const hi = [0, 1, 2].map((i) => Math.max(...all.map((b) => b.max[i])));
  return { parts, joints, size: [r2(hi[0] - lo[0]), r2(hi[1] - lo[1]), r2(hi[2] - lo[2])], depthMm: D };
}

export function intersect(a: Box, b: Box): Box | null {
  const min = [0, 1, 2].map((i) => Math.max(a.min[i], b.min[i])) as Vec3;
  const max = [0, 1, 2].map((i) => Math.min(a.max[i], b.max[i])) as Vec3;
  return min.every((v, i) => v < max[i] - 1e-6) ? { min, max } : null;
}

/* ---- checks ---------------------------------------------------------- */

export type CheckStatus = 'pass' | 'warn' | 'fail';
export interface PrintCheck {
  id: string;
  label: string;
  status: CheckStatus;
  detail: string;
  source: string;
}

export function printChecks(input: Partial<PrintDesign>, layout = layoutRobot(input)): PrintCheck[] {
  const d = clampDesign(input);
  const out: PrintCheck[] = [];
  const [sx, sy, sz] = layout.size;
  const [bx, by, bz] = P3C.bedMm;
  const flat = [sx, sy].sort((a, b) => b - a), bed = [bx, by].sort((a, b) => b - a);
  const fits = flat[0] <= bed[0] && flat[1] <= bed[1] && sz <= bz;
  out.push({
    id: 'bed', label: 'Fits the bed',
    status: fits ? 'pass' : 'fail',
    detail: `${Math.round(sx)} × ${Math.round(sy)} × ${Math.round(sz)} mm on a ${bx} × ${by} × ${bz} mm bed`,
    source: PRINT_SOURCES.specs,
  });
  const t = d.jointThickMm;
  out.push({
    id: 'thickness', label: 'TPU thick enough',
    status: t < TPU_MIN_MM ? 'fail' : t < TPU_GOOD_MM ? 'warn' : 'pass',
    detail: t < TPU_MIN_MM ? `${t} mm tears. Use ${TPU_GOOD_MM}–1.6 mm.`
      : t < TPU_GOOD_MM ? `${t} mm works but wears out. ${TPU_GOOD_MM}–1.6 mm lasts.`
      : `${t} mm`,
    source: PRINT_SOURCES.hinge,
  });
  out.push({
    id: 'bond', label: 'TPU sticks to the shell',
    status: d.rigid === 'PETG' ? 'pass' : 'warn',
    detail: d.rigid === 'PETG' ? 'PETG and TPU bond well.'
      : 'PLA and TPU bond poorly. Turn on Beam interlocking in Bambu Studio, or use PETG.',
    source: PRINT_SOURCES.interlock,
  });
  const minRange = Math.min(...layout.joints.map((j) => j.rangeDeg));
  out.push({
    id: 'range', label: 'Joints can bend',
    status: minRange >= 30 ? 'pass' : 'warn',
    detail: `About ${minRange}° before shells touch${minRange < 30 ? '. Widen the gap.' : ''}`,
    source: 'Geometry estimate from the joint shape',
  });
  out.push({
    id: 'tool', label: 'Printer has the TPU tool',
    status: d.flex === 'TPU 75A' ? 'warn' : 'pass',
    detail: d.flex === 'TPU 75A'
      ? 'Soft 75A needs the 2.85 mm PrintTool (Multi-Material Combo).'
      : '95A runs on the standard 1.75 mm PrintTools.',
    source: PRINT_SOURCES.p3c,
  });
  return out;
}

export function verdict(checks: PrintCheck[]): CheckStatus {
  return checks.some((c) => c.status === 'fail') ? 'fail' : checks.some((c) => c.status === 'warn') ? 'warn' : 'pass';
}

/* ---- meshes ---------------------------------------------------------- */

export interface Mesh { vertices: number[]; triangles: number[] }

/* A box with box-shaped pockets cut out of it, as one watertight mesh.
 * Cuts the box into a grid on every pocket edge, keeps the cells outside
 * all pockets, and emits each cell face that borders empty space. Faces
 * share grid vertices, so the result is closed with no T-junctions. */
export function solidMesh(outer: Box, pockets: Box[] = []): Mesh {
  const cuts = [0, 1, 2].map((i) => {
    const s = new Set<number>([outer.min[i], outer.max[i]]);
    for (const p of pockets) { s.add(Math.max(outer.min[i], p.min[i])); s.add(Math.min(outer.max[i], p.max[i])); }
    return [...s].sort((a, b) => a - b);
  });
  const n = cuts.map((c) => c.length - 1);
  const inPocket = (c: Vec3) => pockets.some((p) => [0, 1, 2].every((i) => c[i] > p.min[i] && c[i] < p.max[i]));
  const full = (i: number, j: number, k: number) => {
    if (i < 0 || j < 0 || k < 0 || i >= n[0] || j >= n[1] || k >= n[2]) return false;
    const c: Vec3 = [(cuts[0][i] + cuts[0][i + 1]) / 2, (cuts[1][j] + cuts[1][j + 1]) / 2, (cuts[2][k] + cuts[2][k + 1]) / 2];
    return !inPocket(c);
  };
  const vertices: number[] = [], triangles: number[] = [];
  const index = new Map<string, number>();
  const v = (i: number, j: number, k: number) => {
    const key = `${i},${j},${k}`;
    let id = index.get(key);
    if (id === undefined) { id = vertices.length / 3; index.set(key, id); vertices.push(cuts[0][i], cuts[1][j], cuts[2][k]); }
    return id;
  };
  const quad = (a: number, b: number, c: number, d: number) => { triangles.push(a, b, c, a, c, d); };
  for (let i = 0; i < n[0]; i++) for (let j = 0; j < n[1]; j++) for (let k = 0; k < n[2]; k++) {
    if (!full(i, j, k)) continue;
    // Counter-clockwise seen from outside.
    if (!full(i - 1, j, k)) quad(v(i, j, k), v(i, j, k + 1), v(i, j + 1, k + 1), v(i, j + 1, k));
    if (!full(i + 1, j, k)) quad(v(i + 1, j, k), v(i + 1, j + 1, k), v(i + 1, j + 1, k + 1), v(i + 1, j, k + 1));
    if (!full(i, j - 1, k)) quad(v(i, j, k), v(i + 1, j, k), v(i + 1, j, k + 1), v(i, j, k + 1));
    if (!full(i, j + 1, k)) quad(v(i, j + 1, k), v(i, j + 1, k + 1), v(i + 1, j + 1, k + 1), v(i + 1, j + 1, k));
    if (!full(i, j, k - 1)) quad(v(i, j, k), v(i, j + 1, k), v(i + 1, j + 1, k), v(i + 1, j, k));
    if (!full(i, j, k + 1)) quad(v(i, j, k + 1), v(i + 1, j, k + 1), v(i + 1, j + 1, k + 1), v(i, j + 1, k + 1));
  }
  return { vertices, triangles };
}

export function mergeMeshes(meshes: Mesh[]): Mesh {
  const out: Mesh = { vertices: [], triangles: [] };
  for (const m of meshes) {
    const base = out.vertices.length / 3;
    out.vertices.push(...m.vertices);
    for (const t of m.triangles) out.triangles.push(t + base);
  }
  return out;
}

/* Rigid shells (one mesh) and TPU joints (one mesh), moved so the robot
 * lies on its back with its lowest corner at the origin. */
export function printMeshes(layout: PrintLayout): { rigid: Mesh; flex: Mesh } {
  const all = [...layout.parts.map((p) => p.box), ...layout.joints.map((j) => j.block)];
  const lo = [0, 1, 2].map((i) => Math.min(...all.map((b) => b.min[i])));
  const shift = (m: Mesh): Mesh => ({ vertices: m.vertices.map((x, i) => r2(x - lo[i % 3])), triangles: m.triangles });
  return {
    rigid: shift(mergeMeshes(layout.parts.map((p) => solidMesh(p.box, p.pockets)))),
    flex: shift(mergeMeshes(layout.joints.map((j) => solidMesh(j.block)))),
  };
}

/* Enclosed volume in mm³ (divergence theorem). */
export function meshVolume(m: Mesh): number {
  let v = 0;
  const p = (i: number): Vec3 => [m.vertices[3 * i], m.vertices[3 * i + 1], m.vertices[3 * i + 2]];
  for (let t = 0; t < m.triangles.length; t += 3) {
    const [a, b, c] = [p(m.triangles[t]), p(m.triangles[t + 1]), p(m.triangles[t + 2])];
    v += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6;
  }
  return v;
}
