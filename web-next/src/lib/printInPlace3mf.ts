/* A Bambu Studio–ready 3MF for the print-in-place robot (lib/printInPlace.ts).
 *
 * One object made of two parts, so Bambu Studio keeps them together and
 * its Beam interlocking can stitch them (it only works inside one object):
 *   part 1  rigid shells  -> filament 1
 *   part 2  TPU joints    -> filament 2
 * The parts and their filament slots follow the 3MF core spec (components
 * plus basematerials, read by any slicer) and Bambu Studio's own
 * Metadata/model_settings.config (an object with <part> entries carrying
 * metadata key="extruder"), the layout Bambu's own 3MF reader expects. */
import { strToU8, zipSync } from 'fflate';
import { P3C, layoutRobot, printMeshes, type Mesh, type PrintDesign, clampDesign } from './printInPlace';

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const num = (n: number) => String(Math.round(n * 1000) / 1000);

function meshXml(m: Mesh): string {
  const v: string[] = [], t: string[] = [];
  for (let i = 0; i < m.vertices.length; i += 3) v.push(`<vertex x="${num(m.vertices[i])}" y="${num(m.vertices[i + 1])}" z="${num(m.vertices[i + 2])}"/>`);
  for (let i = 0; i < m.triangles.length; i += 3) t.push(`<triangle v1="${m.triangles[i]}" v2="${m.triangles[i + 1]}" v3="${m.triangles[i + 2]}"/>`);
  return `<mesh><vertices>${v.join('')}</vertices><triangles>${t.join('')}</triangles></mesh>`;
}

export const RIGID_COLOR = '#E8EEF2';
export const FLEX_COLOR = '#F06A3C';

export function build3mfFiles(input: Partial<PrintDesign>): Record<string, string> {
  const d = clampDesign(input);
  const layout = layoutRobot(d);
  const { rigid, flex } = printMeshes(layout);
  const [sx, sy] = layout.size;
  // Centre on the P3C bed.
  const tx = (P3C.bedMm[0] - sx) / 2, ty = (P3C.bedMm[1] - sy) / 2;
  const title = `RobotForge print-in-place robot ${Math.round(d.heightMm)} mm`;
  const model = `<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
 <metadata name="Title">${esc(title)}</metadata>
 <metadata name="Application">RobotForge</metadata>
 <metadata name="Description">${esc(`Rigid ${d.rigid} shells with ${d.flex} joints printed in place. Filament 1: ${d.rigid}. Filament 2: ${d.flex}.`)}</metadata>
 <resources>
  <basematerials id="10"><base name="${d.rigid}" displaycolor="${RIGID_COLOR}"/><base name="${d.flex}" displaycolor="${FLEX_COLOR}"/></basematerials>
  <object id="1" name="Rigid shells" type="model" pid="10" pindex="0">${meshXml(rigid)}</object>
  <object id="2" name="TPU joints" type="model" pid="10" pindex="1">${meshXml(flex)}</object>
  <object id="3" name="${esc(title)}" type="model"><components><component objectid="1"/><component objectid="2"/></components></object>
 </resources>
 <build><item objectid="3" transform="1 0 0 0 1 0 0 0 1 ${num(tx)} ${num(ty)} 0" printable="1"/></build>
</model>
`;
  const settings = `<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="3">
    <metadata key="name" value="${esc(title)}"/>
    <metadata key="extruder" value="1"/>
    <part id="1" subtype="normal_part">
      <metadata key="name" value="Rigid shells"/>
      <metadata key="extruder" value="1"/>
    </part>
    <part id="2" subtype="normal_part">
      <metadata key="name" value="TPU joints"/>
      <metadata key="extruder" value="2"/>
    </part>
  </object>
</config>
`;
  return {
    '[Content_Types].xml': `<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/><Default Extension="config" ContentType="text/xml"/></Types>
`,
    '_rels/.rels': `<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>
`,
    '3D/3dmodel.model': model,
    'Metadata/model_settings.config': settings,
  };
}

export function build3mf(input: Partial<PrintDesign>): Uint8Array {
  const files = build3mfFiles(input);
  const zipped: Record<string, Uint8Array> = {};
  for (const [k, v] of Object.entries(files)) zipped[k] = strToU8(v);
  return zipSync(zipped, { level: 6 });
}

export function fileName(input: Partial<PrintDesign>): string {
  const d = clampDesign(input);
  return `robotforge-print-in-place-${Math.round(d.heightMm)}mm.3mf`;
}
