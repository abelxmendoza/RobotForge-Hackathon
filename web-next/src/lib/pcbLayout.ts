export const PCB_LAYOUTS_KEY = 'rf.pcb-layouts.v1';
export const KICAD_DATASET = 'https://huggingface.co/datasets/codepawl/kicad-3d-glb';
export const KICAD_REVISION = 'a0781948aa2016bf76cd04011dc1f7f6950d7b6a';

export type KiCadPart = {
  id: string;
  title: string;
  kind: string;
  package: string;
  source_file: string;
  size_mm: [number, number, number];
  web: string;
  engine: string;
  collision: string;
};

export type PcbPlacement = {
  id: string;
  partId: string;
  xMm: number;
  zMm: number;
  yawDeg: number;
};

export type PcbLayout = {
  widthMm: number;
  depthMm: number;
  placements: PcbPlacement[];
};

export const EMPTY_PCB_LAYOUT: PcbLayout = { widthMm: 100, depthMm: 70, placements: [] };

export function kicadAsset(path: string) {
  return `${KICAD_DATASET}/resolve/${KICAD_REVISION}/${path.split('/').map(encodeURIComponent).join('/')}`;
}

export function isWithinBoard(placement: PcbPlacement, part: KiCadPart, layout: PcbLayout) {
  const yaw = placement.yawDeg * Math.PI / 180;
  const [width, , depth] = part.size_mm;
  const xExtent = (width * Math.abs(Math.cos(yaw)) + depth * Math.abs(Math.sin(yaw))) / 2;
  const zExtent = (width * Math.abs(Math.sin(yaw)) + depth * Math.abs(Math.cos(yaw))) / 2;
  return Math.abs(placement.xMm) + xExtent <= layout.widthMm / 2 + 0.0001
    && Math.abs(placement.zMm) + zExtent <= layout.depthMm / 2 + 0.0001;
}
