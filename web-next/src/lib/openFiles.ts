/* Open-build file check — the pure core (zero imports, no DOM, so a
 * node-driven pin test can compile and run it standalone, same
 * convention as lib/webIntent.ts).
 *
 * "Some ship full CAD and STEP files. Others give you almost nothing."
 * This module answers that for one project page: given the markdown
 * Firecrawl read from it (the Worker's /web scrape route), it lists
 * which kinds of build files the page shows, each with the exact text
 * it was seen in. Deterministic rules only, no model.
 *
 * Honesty rules:
 * - A kind is FOUND only when its evidence text literally appears in
 *   the fetched page. Evidence is that snippet, never a paraphrase.
 * - A kind not found is "not seen on this page", never "missing":
 *   files can sit in sub-folders the page does not list. */

export type FileKind = 'print' | 'cad' | 'bom' | 'code' | 'urdf' | 'sim';

export const FILE_KINDS: readonly { kind: FileKind; label: string; hint: string }[] = [
  { kind: 'cad', label: 'CAD', hint: 'Editable design: STEP or the CAD program’s own files' },
  { kind: 'print', label: '3D print', hint: 'Printable parts: STL or 3MF' },
  { kind: 'bom', label: 'Parts list', hint: 'A bill of materials' },
  { kind: 'code', label: 'Code', hint: 'Firmware or control code' },
  { kind: 'urdf', label: 'URDF', hint: 'A robot description for 3D and simulators' },
  { kind: 'sim', label: 'Sim', hint: 'A simulation model: MuJoCo, Gazebo, Isaac, Webots' },
];

/* One list of rules per kind. Each pattern must match real text on
 * the page; the matched text (with a little context) becomes the
 * evidence. Word boundaries keep "step" in "step 3" out of CAD. */
const RULES: Record<FileKind, RegExp[]> = {
  cad: [
    /\b[\w-]+\.(?:step|stp|f3d|f3z|fcstd|sldprt|sldasm|iges|igs|scad)\b/i,
    /\bSTEP (?:files?|models?)\b/i,
    /\b(?:onshape|fusion ?360|freecad|solidworks|openscad)\b/i,
    /\bCAD (?:files?|source|models?)\b/i,
  ],
  print: [
    /\b[\w-]+\.(?:stl|3mf)\b/i,
    /\bSTLs?\b/i, // also a repo's "stl" folder
    /\b3D[- ]print(?:ed|able|ing)? (?:parts|files)\b/i,
  ],
  bom: [
    /\bbill[_ ]of[_ ]materials\b/i,
    /\bBOM\b/,
    /\bparts? list\b/i,
  ],
  code: [
    /\b[\w-]+\.(?:ino|cpp|py|c|rs)\b/,
    /\bfirmware\b/i,
    /\barduino (?:code|sketch|ide)\b/i,
  ],
  urdf: [
    /\b[\w-]+\.(?:urdf|xacro)\b/i,
    /\bURDF\b/,
  ],
  sim: [
    /\bmujoco\b/i,
    /\bgazebo\b/i,
    /\bisaac ?(?:sim|lab|gym)\b/i,
    /\bwebots\b/i,
    /\b[\w-]+\.mjcf\b/i,
  ],
};

export interface FileFinding { kind: FileKind; evidence: string }

function snippet(text: string, index: number, length: number): string {
  const start = Math.max(0, index - 30);
  const end = Math.min(text.length, index + length + 30);
  return text.slice(start, end).replace(/\s+/g, ' ').trim();
}

/* The check itself: one finding per kind seen, in FILE_KINDS order. */
export function detectOpenFiles(markdown: string): FileFinding[] {
  const text = typeof markdown === 'string' ? markdown : '';
  const out: FileFinding[] = [];
  for (const { kind } of FILE_KINDS) {
    for (const rule of RULES[kind]) {
      const m = rule.exec(text);
      if (m) {
        out.push({ kind, evidence: snippet(text, m.index, m[0].length) });
        break;
      }
    }
  }
  return out;
}

/* The page to read for a live check: a public https URL only. */
export function checkableUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    if (u.protocol !== 'https:' || u.username || u.password) return null;
    return u.href;
  } catch {
    return null;
  }
}
