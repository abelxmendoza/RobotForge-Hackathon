'use client';
/* Budget humanoids (/humanoids/): open-source humanoid builds from
 * about $50 to $900, cheapest first, with which build files each one
 * really ships. The recorded rows come from Robotheca's pages, read
 * with Firecrawl (lib/openHumanoids.ts). "Check files" reads the
 * project's own page again, live, through the Worker's /web route
 * (Firecrawl), and lib/openFiles.ts lists what that page shows. */
import { useMemo, useState } from 'react';
import { postJSON } from '@/components/forge/live';
import { FILE_KINDS, checkableUrl, detectOpenFiles, type FileFinding, type FileKind } from '@/lib/openFiles';
import { OPEN_HUMANOIDS, OPEN_HUMANOIDS_SOURCE, type OpenHumanoid } from '@/lib/openHumanoids';
import './humanoids.css';

type Filter = 'all' | 'cheap' | 'cad';
const FILTERS: { id: Filter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'cheap', label: 'Under $200' },
  { id: 'cad', label: 'Ships CAD' },
];

type Check =
  | { state: 'busy' }
  | { state: 'done'; found: FileFinding[]; at: string; url: string }
  | { state: 'error'; message: string };

function money(n: number | null): string {
  return n === null ? '—' : '$' + Math.round(n).toLocaleString('en-US');
}

function errorText(e: unknown): string {
  const err = e as { code?: string; status?: number };
  if (err.code === 'demo_mode' || err.code === 'auth_required' || err.status === 401) return 'Sign in to check live.';
  if (err.code === 'firecrawl_not_configured' || err.status === 501) return 'Live check is off right now.';
  if (err.status === 429) return 'Daily limit reached. Try tomorrow.';
  return 'Could not read that page. Nothing changed.';
}

function FileChips({ files, found }: { files: OpenHumanoid['files']; found?: FileFinding[] }) {
  const live = found ? new Map(found.map((f) => [f.kind, f.evidence])) : null;
  return (
    <ul className="oh-files" aria-label="Build files">
      {FILE_KINDS.map(({ kind, label, hint }) => {
        const on = live ? live.has(kind) : files[kind] === true;
        const unknown = !live && files[kind] == null;
        const title = live
          ? (on ? `Seen on the page: “${live.get(kind)}”` : 'Not seen on this page')
          : `${hint}${unknown ? ' (not recorded)' : on ? '' : ' (not shipped)'}`;
        return (
          <li key={kind} className={'oh-file' + (on ? ' on' : '') + (kind === 'cad' ? ' cad' : '')} title={title}>
            {label}
          </li>
        );
      })}
    </ul>
  );
}

function Row({ r, rank }: { r: OpenHumanoid; rank: number }) {
  const [check, setCheck] = useState<Check | null>(null);
  const target = checkableUrl(r.repo);

  const run = async () => {
    if (!target) return;
    setCheck({ state: 'busy' });
    try {
      const body = await postJSON<{ mode?: string; markdown?: string }>('/web', { mode: 'scrape', url: target });
      if (!body || typeof body.markdown !== 'string' || !body.markdown) throw new Error('empty');
      setCheck({ state: 'done', found: detectOpenFiles(body.markdown), at: new Date().toLocaleTimeString(), url: target });
    } catch (e) {
      setCheck({ state: 'error', message: errorText(e) });
    }
  };

  return (
    <li className="oh-row">
      <span className="oh-rank" aria-hidden="true">{rank}</span>
      <div className="oh-main">
        <div className="oh-top">
          <h2>{r.name}</h2>
          <span className="oh-cost" title={r.costText ?? undefined}>{money(r.costUsd)}</span>
        </div>
        <p className="oh-kind">{r.kind}</p>
        <FileChips files={r.files} />
        {r.score !== null && (
          <div className="oh-score" title="Robotheca buildability: how complete the published files are, not a rating of the robot">
            <span className="oh-bar"><i style={{ width: r.score + '%' }} /></span>
            <span>{r.score}/100 buildable</span>
          </div>
        )}
        <p className="oh-meta">
          {r.license ?? 'License not stated'}
          {r.repo && <> · <a href={r.repo} target="_blank" rel="noreferrer">Source ↗</a></>}
          {r.robotheca && <> · <a href={r.robotheca} target="_blank" rel="noreferrer">Robotheca ↗</a></>}
        </p>
        {target && (
          <div className="oh-check">
            <button type="button" className="btn btn-sm" onClick={run} disabled={check?.state === 'busy'}>
              {check?.state === 'busy' ? 'Reading…' : 'Check files live'}
            </button>
            {check?.state === 'done' && (
              <div className="oh-live" role="status">
                <span className="oh-live-head">Read just now ({check.at}) with Firecrawl: {check.found.length} of 6 seen on the page</span>
                <FileChips files={r.files} found={check.found} />
              </div>
            )}
            {check?.state === 'error' && <span className="oh-err" role="status">{check.message}</span>}
          </div>
        )}
      </div>
    </li>
  );
}

export default function OpenHumanoids() {
  const [filter, setFilter] = useState<Filter>('all');
  const rows = useMemo(() => {
    const sorted = [...OPEN_HUMANOIDS].sort((a, b) => (a.costUsd ?? 1e9) - (b.costUsd ?? 1e9));
    if (filter === 'cheap') return sorted.filter((r) => r.costUsd !== null && r.costUsd < 200);
    if (filter === 'cad') return sorted.filter((r) => r.files.cad === true);
    return sorted;
  }, [filter]);
  const withCad = OPEN_HUMANOIDS.filter((r) => r.files.cad === true).length;

  return (
    <div className="oh">
      <div className="page-head">
        <div>
          <h1>Budget humanoids</h1>
          <p className="lede">
            {OPEN_HUMANOIDS.length} open-source builds from $50 to $900. Lit means the project ships it.
            Only {withCad} ship editable CAD.
          </p>
        </div>
      </div>

      <div className="oh-filters" role="group" aria-label="Filter">
        {FILTERS.map((f) => (
          <button key={f.id} type="button" className="chip" aria-pressed={filter === f.id} onClick={() => setFilter(f.id)}>
            {f.label}
          </button>
        ))}
      </div>

      <ol className="oh-list">
        {rows.map((r, i) => <Row key={r.id} r={r} rank={i + 1} />)}
      </ol>

      <p className="oh-foot">
        Prices are the creators’ own, converted to dollars. File facts read from{' '}
        <a href={OPEN_HUMANOIDS_SOURCE.url} target="_blank" rel="noreferrer">Robotheca</a> with Firecrawl on{' '}
        {OPEN_HUMANOIDS_SOURCE.readOn}. List from{' '}
        <a href={OPEN_HUMANOIDS_SOURCE.postUrl} target="_blank" rel="noreferrer">Daniel Dominguez</a>.
      </p>
    </div>
  );
}
