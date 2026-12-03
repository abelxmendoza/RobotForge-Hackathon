/* Budget humanoids: the open-source builds from Daniel Dominguez's X
 * post (2026-12-02, "20 open-source builds, ranked, from $50 to $900";
 * the post names 17). Pure data, zero imports.
 *
 * Read with Firecrawl on 2026-12-03:
 * - Robots listed on Robotheca (robotheca.org) take its recorded
 *   facts: cost as the creator states it, buildability score (how
 *   complete the published files are, NOT a rating of the robot),
 *   which files the repo ships, and licences, pinned to a commit.
 * - The rest come from each project's own official page (`source`).
 * - Cost: the creator's price where Robotheca records one, else the
 *   post's figure (`costText` says which). Ranges use the low end.
 *
 * File flags: true = the source says it ships them, false = the
 * source says it does not, null = not stated (never guessed). */

export interface OpenHumanoid {
  id: string;
  name: string;
  kind: string;
  costUsd: number | null;
  costText: string;
  score: number | null; // Robotheca buildability, 0-100
  files: { cad: boolean | null; print: boolean | null; bom: boolean | null; code: boolean | null; urdf: boolean | null; sim: boolean | null };
  license: string | null;
  repo: string | null; // the page a live check reads
  robotheca: string | null;
  source: string; // where the file facts were read
}

export const OPEN_HUMANOIDS_SOURCE = {
  url: 'https://robotheca.org/explore/humanoids',
  postUrl: 'https://x.com/dominguezdaniel/status/2128215647989408196',
  readOn: '3 Dec 2026',
};

export const OPEN_HUMANOIDS: OpenHumanoid[] = [
  {
    id: 'otto-diy', name: 'Otto DIY', kind: 'Walking desktop biped',
    costUsd: 50, costText: '~$50 (X post)', score: null,
    files: { cad: null, print: true, bom: true, code: true, urdf: null, sim: null },
    license: 'CC BY-SA 4.0', repo: 'https://github.com/OttoDIY/OttoDIYLib', robotheca: null,
    source: 'https://wikifactory.com/+OttoDIY/otto-diy/v/9143c92',
  },
  {
    id: 'roboprime', name: 'RoboPrime', kind: 'Servo humanoid',
    costUsd: 60, costText: '$60 (creator, on Robotheca)', score: 69,
    files: { cad: false, print: true, bom: true, code: true, urdf: false, sim: false },
    license: 'GPL-3.0', repo: 'https://github.com/simonepri/roboprime', robotheca: 'https://robotheca.org/robots/roboprime',
    source: 'https://robotheca.org/robots/roboprime',
  },
  {
    id: 'zowi', name: 'Zowi', kind: 'Walking desktop biped',
    costUsd: 105, costText: '~€100 (X post)', score: 69,
    files: { cad: true, print: true, bom: false, code: true, urdf: false, sim: false },
    license: 'CC BY-SA 4.0 hardware, GPL-3.0 code', repo: 'https://github.com/JavierIH/zowi', robotheca: 'https://robotheca.org/robots/zowi',
    source: 'https://robotheca.org/robots/zowi',
  },
  {
    id: 'nova-desktop', name: 'Nova Desktop Humanoid', kind: 'Desktop humanoid with camera',
    costUsd: 150, costText: '$150 (creator, on Robotheca)', score: 63,
    files: { cad: false, print: true, bom: true, code: true, urdf: false, sim: false },
    license: 'MIT', repo: 'https://github.com/danielhany987-cloud/Nova', robotheca: 'https://robotheca.org/robots/nova-desktop-humanoid',
    source: 'https://robotheca.org/robots/nova-desktop-humanoid',
  },
  {
    id: 'bambot', name: 'Bambot', kind: 'Wheeled humanoid, two arms',
    costUsd: 300, costText: '$300 without power bank and computer (creator, on Robotheca)', score: 79,
    files: { cad: false, print: true, bom: true, code: true, urdf: true, sim: false },
    license: 'Apache-2.0', repo: 'https://github.com/timqian/bambot', robotheca: 'https://robotheca.org/robots/bambot',
    source: 'https://robotheca.org/robots/bambot',
  },
  {
    id: 'rapiro', name: 'Rapiro', kind: 'Raspberry Pi humanoid kit',
    costUsd: 390, costText: '~$390-400 (X post)', score: null,
    files: { cad: null, print: true, bom: true, code: true, urdf: null, sim: null },
    license: 'Public domain (design files)', repo: 'https://github.com/Ishiwatari/RAPIRO', robotheca: null,
    source: 'https://www.rapiro.com/downloads/',
  },
  {
    id: 'valera', name: 'Valera', kind: 'Social robot',
    costUsd: 390, costText: '~$390-400 (X post)', score: null,
    files: { cad: null, print: true, bom: null, code: true, urdf: null, sim: null },
    license: 'MIT', repo: 'https://github.com/goodlancer-org/valera', robotheca: null,
    source: 'https://github.com/goodlancer-org/valera',
  },
  {
    id: 'reachy-mini-lite', name: 'Reachy Mini Lite', kind: 'Desktop robot head',
    costUsd: 390, costText: '~$390-400 (X post)', score: null,
    files: { cad: null, print: null, bom: null, code: true, urdf: null, sim: true },
    license: 'Apache-2.0 code, CC BY-SA-NC hardware', repo: 'https://github.com/pollen-robotics/reachy_mini', robotheca: null,
    source: 'https://github.com/pollen-robotics/reachy_mini',
  },
  {
    id: 'open-duck-mini', name: 'Open Duck Mini', kind: 'Small walking biped',
    costUsd: 390, costText: '~$390-400 (X post)', score: null,
    files: { cad: true, print: true, bom: true, code: true, urdf: true, sim: true },
    license: 'Apache-2.0', repo: 'https://github.com/apirrone/Open_Duck_Mini', robotheca: null,
    source: 'https://github.com/apirrone/Open_Duck_Mini/blob/v2/docs/print_guide.md',
  },
  {
    id: 'microduck', name: 'MicroDuck', kind: 'Tiny walking biped',
    costUsd: 390, costText: '~$390-400 (X post)', score: 44,
    files: { cad: true, print: false, bom: false, code: false, urdf: false, sim: false },
    license: 'Non-commercial, source available', repo: 'https://github.com/laotawayer/microduck', robotheca: 'https://robotheca.org/robots/microduck',
    source: 'https://robotheca.org/robots/microduck',
  },
  {
    id: 'plen2', name: 'PLEN2', kind: 'Desktop humanoid',
    costUsd: 499, costText: '~$499 (X post)', score: null,
    files: { cad: true, print: true, bom: null, code: null, urdf: null, sim: null },
    license: 'CC BY 4.0', repo: 'https://github.com/plenprojectcompany/plen-3DModel_Fusion360', robotheca: null,
    source: 'https://github.com/plenprojectcompany/plen-3DModel_Fusion360/blob/master/README.md',
  },
  {
    id: 'halley', name: 'Halley', kind: 'Ambassador humanoid',
    costUsd: 500, costText: '~$500-800 (X post)', score: null,
    files: { cad: true, print: true, bom: null, code: true, urdf: null, sim: null },
    license: 'GPL-2.0', repo: 'https://github.com/johnchoi313/Halley-Ambassador-Robot-001', robotheca: null,
    source: 'https://github.com/johnchoi313/Halley-Ambassador-Robot-001/tree/master/Halley%20CAD',
  },
  {
    id: 'robotis-mini', name: 'ROBOTIS MINI', kind: 'Servo humanoid kit',
    costUsd: 540, costText: '~$540 (X post)', score: null,
    files: { cad: true, print: true, bom: null, code: true, urdf: null, sim: null },
    license: null, repo: 'https://github.com/ROBOTIS-GIT/emanual/blob/master/docs/en/edu/mini.md', robotheca: null,
    source: 'https://github.com/ROBOTIS-GIT/emanual/blob/master/docs/en/edu/mini.md#download',
  },
  {
    id: 'microban', name: 'Microban', kind: 'Small walking humanoid',
    costUsd: 567, costText: '$567.35 (creator, on Robotheca)', score: 94,
    files: { cad: true, print: true, bom: true, code: true, urdf: false, sim: true },
    license: 'CC BY-NC-SA 4.0 hardware, GPL-3.0 code', repo: 'https://github.com/Rhoban/microban', robotheca: 'https://robotheca.org/robots/microban',
    source: 'https://robotheca.org/robots/microban',
  },
  {
    id: 'endeavor-ii', name: 'Endeavor II', kind: 'Walking humanoid',
    costUsd: 600, costText: '$600 (creator, on Robotheca)', score: 69,
    files: { cad: true, print: true, bom: false, code: true, urdf: false, sim: false },
    license: 'MIT', repo: 'https://github.com/ProtoDane/EndeavorHumanoid', robotheca: 'https://robotheca.org/robots/endeavor-ii',
    source: 'https://robotheca.org/robots/endeavor-ii',
  },
  {
    id: 'xlerobot', name: 'XLeRobot', kind: 'Wheeled dual-arm robot',
    costUsd: 660, costText: '~$660 (X post)', score: null,
    files: { cad: true, print: true, bom: true, code: true, urdf: true, sim: true },
    license: 'Apache-2.0', repo: 'https://github.com/Vector-Wangel/XLeRobot', robotheca: null,
    source: 'https://xlerobot.readthedocs.io/en/latest/hardware/getting_started/3d.html',
  },
  {
    id: 'inmoov', name: 'InMoov', kind: 'Life-size upper body',
    costUsd: 900, costText: '~$900 for the upper body (X post)', score: null,
    files: { cad: null, print: true, bom: true, code: true, urdf: null, sim: null },
    license: 'CC BY-NC 3.0', repo: 'https://inmoov.fr/download/', robotheca: null,
    source: 'https://inmoov.fr/download/',
  },
];
