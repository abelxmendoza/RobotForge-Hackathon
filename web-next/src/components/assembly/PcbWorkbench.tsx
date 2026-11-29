'use client';

import { useEffect, useMemo, useState, type FormEvent } from 'react';
import dynamic from 'next/dynamic';
import { assetPath } from '@/components/home/asset';
import {
  EMPTY_PCB_LAYOUT,
  KICAD_DATASET,
  KICAD_REVISION,
  PCB_LAYOUTS_KEY,
  isWithinBoard,
  kicadAsset,
  type KiCadPart,
  type PcbLayout,
  type PcbPlacement,
} from '@/lib/pcbLayout';
import { downloadJSON, readStore, uid, useStore } from '@/lib/store';
import styles from './PcbWorkbench.module.css';

const PcbScene = dynamic(() => import('./PcbScene'), {
  ssr: false,
  loading: () => <p role="status">Starting 3D preview…</p>,
});
const PAGE_SIZE = 30;
const CATALOG = assetPath('models/kicad/catalog.json');
type Layouts = Record<string, PcbLayout>;

function BoardEditor({ robotId, parts }: { robotId: string; parts: KiCadPart[] }) {
  const [layouts, save, ready] = useStore<Layouts>(PCB_LAYOUTS_KEY, {});
  const layout = layouts[robotId] ?? EMPTY_PCB_LAYOUT;
  const catalog = useMemo(() => new Map(parts.map((part) => [part.id, part])), [parts]);
  const kinds = useMemo(() => [...new Set(parts.map((part) => part.kind))].sort(), [parts]);
  const [search, setSearch] = useState('');
  const [kind, setKind] = useState('');
  const [page, setPage] = useState(0);
  const [chosenId, setChosenId] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [showHulls, setShowHulls] = useState(false);
  const [notice, setNotice] = useState('');

  const terms = search.trim().toLowerCase().split(/\s+/);
  const matching = parts.filter((part) =>
    (!kind || part.kind === kind) && terms.every((term) =>
      `${part.title} ${part.package} ${part.source_file}`.toLowerCase().includes(term),
    ),
  );
  const visible = matching.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  const chosen = visible.find((part) => part.id === chosenId) ?? visible[0];
  const selected = layout.placements.find((placement) => placement.id === selectedId)
    ?? layout.placements.at(-1);
  const selectedPart = selected && catalog.get(selected.partId);

  function update(change: (current: PcbLayout) => PcbLayout) {
    const latest = readStore<Layouts>(PCB_LAYOUTS_KEY, {});
    const error = save({ ...latest, [robotId]: change(latest[robotId] ?? EMPTY_PCB_LAYOUT) });
    setNotice(error ?? '');
    return !error;
  }

  function addPart() {
    if (!chosen) return;
    const placement: PcbPlacement = { id: uid('pcb'), partId: chosen.id, xMm: 0, zMm: 0, yawDeg: 0 };
    if (update((current) => ({ ...current, placements: [...current.placements, placement] }))) {
      setSelectedId(placement.id);
    }
  }

  function resizeBoard(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const widthMm = Number(data.get('width'));
    const depthMm = Number(data.get('depth'));
    update((current) => ({ ...current, widthMm, depthMm }));
  }

  function movePart(event: FormEvent<HTMLFormElement>, placement: PcbPlacement) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const xMm = Number(data.get('x'));
    const zMm = Number(data.get('z'));
    const yawDeg = Number(data.get('yaw'));
    update((current) => ({
      ...current,
      placements: current.placements.map((item) =>
        item.id === placement.id ? { ...item, xMm, zMm, yawDeg } : item,
      ),
    }));
  }

  function exportBoard() {
    downloadJSON('pcb-layout.json', {
      format: 'robotforge-pcb-layout-v1',
      robotId,
      units: 'mm',
      axes: 'X right, Y up, Z forward in model coordinates; origin at center of board top',
      source: { dataset: KICAD_DATASET, revision: KICAD_REVISION },
      ...layout,
      parts: [...new Set(layout.placements.map((placement) => placement.partId))].flatMap((id) => {
        const part = catalog.get(id);
        return part ? [{
          id,
          name: part.title,
          sourceFile: part.source_file,
          visualGlb: kicadAsset(part.engine),
          collisionGlb: kicadAsset(part.collision),
        }] : [];
      }),
    });
  }

  return (
    <div className={styles.workbench}>
      <p className={styles.note}>Place KiCad packages on a board at actual size. X and Z are measured from the center of the board.</p>
      <div className={styles.grid}>
        <div>
          <PcbScene layout={layout} catalog={catalog} showHulls={showHulls} />
          <div className={styles.actions}>
            <label className={styles.toggle}>
              <input type="checkbox" checked={showHulls} onChange={(event) => setShowHulls(event.target.checked)} />
              Show convex hulls
            </label>
            <button className="btn btn-sm" type="button" disabled={!ready} onClick={exportBoard}>Export PCB layout</button>
          </div>
          <form className={styles.fields} onSubmit={resizeBoard} key={`${layout.widthMm}:${layout.depthMm}`}>
            <label className="g-field">Board width (mm)<input name="width" type="number" defaultValue={layout.widthMm} required min="5" max="500" step="0.1" /></label>
            <label className="g-field">Board depth (mm)<input name="depth" type="number" defaultValue={layout.depthMm} required min="5" max="500" step="0.1" /></label>
            <button className="btn btn-sm" disabled={!ready}>Resize board</button>
          </form>
        </div>
        <div>
          <h4>KiCad parts</h4>
          <div className={styles.fields}>
            <label className="g-field">
              Search packages
              <input type="search" value={search} onChange={(event) => { setSearch(event.target.value); setPage(0); }} placeholder="USB-C, QFN, relay…" />
            </label>
            <label className="g-field">
              Part type
              <select value={kind} onChange={(event) => { setKind(event.target.value); setPage(0); }}>
                <option value="">All types</option>
                {kinds.map((type) => <option value={type} key={type}>{type.replaceAll('-', ' ')}</option>)}
              </select>
            </label>
          </div>
          {chosen ? (
            <label className="g-field">
              Package
              <select value={chosen.id} onChange={(event) => setChosenId(event.target.value)}>
                {visible.map((part) => <option key={part.id} value={part.id}>{part.title}</option>)}
              </select>
            </label>
          ) : <p role="status">No matching KiCad packages.</p>}
          <div className={styles.actions}>
            <button className="btn btn-sm" type="button" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
            <span className={styles.note}>{matching.length ? `${page * PAGE_SIZE + 1}–${page * PAGE_SIZE + visible.length} of ${matching.length}` : '0 packages'}</span>
            <button className="btn btn-sm" type="button" disabled={(page + 1) * PAGE_SIZE >= matching.length} onClick={() => setPage(page + 1)}>Next</button>
          </div>
          {chosen && <p className={styles.note}>{[chosen.size_mm[0], chosen.size_mm[2], chosen.size_mm[1]].join(' × ')} mm (width × depth × height)</p>}
          <button className="btn btn-primary btn-sm" type="button" disabled={!chosen || !ready} onClick={addPart}>Add to board</button>
          <h4>Placed parts ({layout.placements.length})</h4>
          {selected && (
            <>
              <label className="g-field">
                Edit placement
                <select value={selected.id} onChange={(event) => setSelectedId(event.target.value)}>
                  {layout.placements.map((placement, index) =>
                    <option key={placement.id} value={placement.id}>{index + 1}. {catalog.get(placement.partId)?.title ?? placement.partId}</option>,
                  )}
                </select>
              </label>
              <form
                className={styles.fields}
                key={`${selected.id}:${selected.xMm}:${selected.zMm}:${selected.yawDeg}`}
                onSubmit={(event) => movePart(event, selected)}
              >
                <label className="g-field">X (mm)<input name="x" type="number" required min="-500" max="500" step="0.1" defaultValue={selected.xMm} /></label>
                <label className="g-field">Z (mm)<input name="z" type="number" required min="-500" max="500" step="0.1" defaultValue={selected.zMm} /></label>
                <label className="g-field">Yaw (°)<input name="yaw" type="number" required min="-360" max="360" step="1" defaultValue={selected.yawDeg} /></label>
                <button className="btn btn-sm" disabled={!ready}>Save placement</button>
              </form>
              {selectedPart && !isWithinBoard(selected, selectedPart, layout) && (
                <p role="status">The selected package extends beyond the board edge.</p>
              )}
              <div className={styles.actions}>
                <button className="btn btn-sm" type="button" disabled={!ready} onClick={() => update((current) => ({
                  ...current,
                  placements: current.placements.filter((placement) => placement.id !== selected.id),
                }))}>Remove part</button>
                {selectedPart && (
                  <>
                    <a href={kicadAsset(selectedPart.engine)}>Model GLB</a>
                    <a href={kicadAsset(selectedPart.collision)}>Hull GLB</a>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      </div>
      {notice && <p role="alert">{notice}</p>}
      <p className={styles.note}>
        Layouts are saved in this browser for the selected robot. PCB visualization only.
        {' '}Models by KiCad contributors, converted by <a href={KICAD_DATASET}>CodePawl</a>.
        {' '}<a href={assetPath('models/kicad/NOTICE.txt')}>CC BY-SA 4.0 and credits</a>
      </p>
    </div>
  );
}

export default function PcbWorkbench({ robotId, expanded = false }: { robotId: string; expanded?: boolean }) {
  const [open, setOpen] = useState(expanded);
  const [parts, setParts] = useState<KiCadPart[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!open || parts) return;
    const controller = new AbortController();
    void fetch(CATALOG, { signal: controller.signal }).then((response) => {
      if (!response.ok) throw new Error('Catalog unavailable');
      return response.json() as Promise<KiCadPart[]>;
    }).then((catalog) => {
      if (!controller.signal.aborted) setParts(catalog);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [open, parts, attempt]);

  const content = open && (parts ? <BoardEditor key={robotId} robotId={robotId} parts={parts} /> : failed ? (
    <div role="status">
      <p>The KiCad catalog could not be loaded.</p>
      <button className="btn btn-sm" type="button" onClick={() => { setFailed(false); setAttempt(attempt + 1); }}>Retry catalog</button>
    </div>
  ) : <p role="status">Loading KiCad catalog…</p>);

  return expanded ? content : (
    <details className="ws-disclosure" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>PCB workbench</summary>
      {content}
    </details>
  );
}
