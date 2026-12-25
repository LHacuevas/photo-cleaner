import { useEffect, useState } from 'react';
import { Check, Copy, HardDrive, History, RefreshCw, Terminal } from 'lucide-react';
import api, { apiErrorMessage } from '../services/api';
import './CatalogCommands.css';

/**
 * The catalogued disks and a cheat sheet for backend/catalog.py: pick an order and its options
 * and get the exact command line to paste in a console. Nothing is run from here: a scan can
 * take hours, and in its own console it survives a backend restart.
 *
 * `volumes` (from GET /catalog/volumes) can be passed by a page that already has them;
 * without it the component asks for them itself. `showVolumes={false}` hides the disks table
 * for a page that shows the disks its own way (the disk names still fill the selectors).
 * `showRuns={false}` hides the history of runs (GET /catalog/runs).
 */

const PYTHON = '..\\.venv\\Scripts\\python.exe catalog.py';
const ROLES = ['archivo', 'backup', 'trabajo'];
const NEW_DISK = '';

// Same units as catalog.py prints (powers of 1000, like disk makers)
function humanSize(size) {
  if (size == null) {
    return '—';
  }
  for (const [unit, factor] of [['TB', 1e12], ['GB', 1e9], ['MB', 1e6], ['KB', 1e3]]) {
    if (size >= factor) {
      return `${(size / factor).toFixed(1)} ${unit}`;
    }
  }
  return `${size} B`;
}

// The catalog stores UTC without an offset
function formatScanDate(value) {
  if (!value) {
    return 'never';
  }
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

/**
 * One argument for cmd.exe. A backslash right before the closing quote would escape it, so
 * a quoted path loses its trailing backslashes (a bare drive root like E:\ needs no quotes).
 */
function quote(text) {
  const clean = text.trim().replaceAll('"', '');
  if (clean && !/[\s&|<>^()%!,;=]/.test(clean)) {
    return clean;
  }
  return `"${clean.replace(/\\+$/, '')}"`;
}

function buildCommand(order, form) {
  const parts = [PYTHON, order];
  if (order === 'escanear') {
    parts.push(quote(form.path || 'E:\\'));
    const name = form.disk === NEW_DISK ? form.newName : form.disk;
    if (name.trim()) {
      parts.push('--nombre', quote(name));
    }
    if (form.disk === NEW_DISK && form.role !== 'archivo') {
      parts.push('--rol', form.role);
    }
    if (form.threads) {
      parts.push('--hilos', String(form.threads));
    }
    if (form.screenOn) {
      parts.push('--pantalla-encendida');
    }
  } else if (order === 'comparar') {
    parts.push(quote(form.diskA || 'DISCO A'), quote(form.diskB || 'DISCO B'));
    if (form.inA.trim()) {
      parts.push('--en-a', quote(form.inA));
    }
    if (form.inB.trim()) {
      parts.push('--en-b', quote(form.inB));
    }
  } else if (order === 'cobertura') {
    parts.push(...form.coverageDisks.map(quote));
    if (form.allFiles) {
      parts.push('--todos');
    }
  } else if (order === 'estado') {
    if (form.singleCopy) {
      parts.push('--una-copia');
      if (form.allFiles) {
        parts.push('--todos');
      }
    }
  }
  return parts.join(' ');
}

const ORDERS = [
  {
    id: 'escanear',
    label: 'Scan a disk',
    help: 'Catalogs a whole disk or one of its folders. Read-only: nothing is written to the disk. '
      + 'It can be stopped with Ctrl+C and launched again: what is already catalogued and unchanged is not read again.',
  },
  {
    id: 'comparar',
    label: 'Compare two disks',
    help: 'Compares the contents of two disks (or one folder of each), whatever their folder layout: '
      + 'what is only on one of them, unreadable files and files that disappeared. Leaves a CSV for Excel in backend\\informes\\.',
  },
  {
    id: 'cobertura',
    label: 'Coverage',
    help: 'On how many disks each photo and video is, and what each disk lacks to have everything. '
      + 'Empty files and damaged photos are listed apart: they must be recovered, not copied.',
  },
  {
    id: 'estado',
    label: 'Status',
    help: 'Catalogued disks and how many contents are on a single disk.',
  },
];

function CopyButton({ text }) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) {
      return undefined;
    }
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      window.prompt('Copy the command:', text);
    }
  };

  return (
    <button type="button" className="btn btn-secondary catalog-copy" onClick={copy} title="Copy to clipboard">
      {copied ? <Check size={16} /> : <Copy size={16} />}
      {copied ? 'Copied' : 'Copy'}
    </button>
  );
}

function VolumesTable({ volumes }) {
  if (volumes.length === 0) {
    return <p className="catalog-empty">No disk catalogued yet: start by scanning one below.</p>;
  }
  return (
    <div className="catalog-table-wrap">
      <table className="catalog-table">
        <thead>
          <tr>
            <th>Disk</th>
            <th>Role</th>
            <th className="num">Files</th>
            <th className="num">Size</th>
            <th>Last scan</th>
            <th>Problems</th>
          </tr>
        </thead>
        <tbody>
          {volumes.map((v) => {
            const problems = [
              [v.errors, 'unreadable'], [v.flagged, 'empty or damaged'], [v.missing, 'gone'],
            ].filter(([n]) => n);
            return (
              <tr key={v.name}>
                <td className="catalog-disk-name"><HardDrive size={16} /> {v.name}</td>
                <td>{v.role}</td>
                <td className="num">{(v.files ?? 0).toLocaleString()}</td>
                <td className="num">
                  {humanSize(v.bytes)}
                  {v.capacity ? <span className="catalog-muted"> / {humanSize(v.capacity)}</span> : null}
                </td>
                <td>{formatScanDate(v.last_scanned)}</td>
                <td className={problems.length ? 'catalog-warn' : 'catalog-muted'}>
                  {problems.length ? problems.map(([n, what]) => `${n.toLocaleString()} ${what}`).join(', ') : 'none'}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function formatDuration(seconds) {
  if (seconds == null) {
    return 'not finished';
  }
  const s = Math.round(seconds);
  if (s >= 3600) {
    return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')} min`;
  }
  if (s >= 60) {
    return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`;
  }
  return `${s} s`;
}

const ORDER_NAMES = {
  escanear: 'Scan', comparar: 'Compare', cobertura: 'Coverage', copiar: 'Copy', renombrar: 'Rename', reparar: 'Repair',
  sincronizar: 'Sync', reducir: 'Apply', duplicados: 'Duplicates', vaciar: 'Empty trash',
  olvidar: 'Forget deleted',
};
const OUTCOMES = {
  ok: ['OK', 'ok'],
  'con avisos': ['With warnings', 'warn'],
  interrumpido: ['Interrupted', 'warn'],
  error: ['Error', 'error'],
  'en curso': ['Running or closed', 'muted'],
};

function countList(summary, fields) {
  return fields
    .filter(([key]) => summary[key])
    .map(([key, what]) => `${summary[key].toLocaleString()} ${what}`);
}

function runNumbers(run) {
  const s = run.summary || {};
  if (run.error) {
    return run.error;
  }
  if (run.command === 'escanear' && s.files != null) {
    return [
      `${s.files.toLocaleString()} files`, `${(s.new ?? 0).toLocaleString()} new`,
      ...countList(s, [['moved', 'moved'], ['changed', 'changed'], ['missing', 'gone'], ['errors', 'unreadable'],
        ['empty', 'empty'], ['damaged_images', 'damaged'], ['unreadable_dirs', 'unreadable folders']]),
      s.bytes_hashed ? `${humanSize(s.bytes_hashed)} read` : null,
    ].filter(Boolean).join(', ');
  }
  if (run.command === 'comparar' && s.common != null) {
    if (s.identical) {
      return 'identical';
    }
    return [
      `${s.common.toLocaleString()} on both`, `${s.only_a.toLocaleString()} only in A`,
      `${s.only_b.toLocaleString()} only in B`,
      ...countList(s, [['unreadable', 'unreadable'], ['empty', 'empty'], ['damaged_images', 'damaged']]),
    ].join(', ');
  }
  if (run.command === 'cobertura' && s.total != null) {
    const single = s.by_count?.['1'];
    return [
      `${s.total.toLocaleString()} distinct`,
      single ? `${single.toLocaleString()} on a single disk` : null,
      s.flagged ? `${s.flagged.toLocaleString()} empty or damaged` : null,
      s.complete ? 'complete' : null,
    ].filter(Boolean).join(', ');
  }
  if (['copiar', 'reparar', 'sincronizar'].includes(run.command) && s.copied != null) {
    const targets = Object.entries(s.targets || {});
    const perTarget = targets.length > 1
      ? ` (${targets.map(([name, t]) => `${name}: ${(t.copied ?? 0).toLocaleString()}`).join(', ')})`
      : '';
    return [
      `${s.copied.toLocaleString()} copied, ${humanSize(s.bytes ?? 0)}${perTarget}`,
      ...countList(s, [['replaced_versions', 'replaced a reduced version'], ['replaced_damaged', 'replaced a damaged file'],
        ['set_aside', 'damaged set aside'], ['deleted', 'empty deleted'], ['failed', 'failed'], ['skipped', 'skipped']]),
    ].join(', ');
  }
  if (run.command === 'duplicados' && s.moved != null) {
    return [
      `${s.moved.toLocaleString()} identical copies to the trash, ${humanSize(s.bytes ?? 0)}`,
      ...countList(s, [['favorites', 'marked as favorites'], ['failed', 'failed']]),
    ].join(', ');
  }
  if (run.command === 'vaciar' && s.deleted != null) {
    return [
      `${s.deleted.toLocaleString()} deleted for good, ${humanSize(s.bytes ?? 0)}`,
      ...countList(s, [['kept', 'kept'], ['failed', 'failed']]),
    ].join(', ');
  }
  if (run.command === 'olvidar' && s.files != null) {
    return `${s.files.toLocaleString()} files deleted by hand forgotten, ${humanSize(s.bytes ?? 0)}`;
  }
  if (run.command === 'renombrar' && s.to != null) {
    return `${s.from} → ${s.to}, ${(s.files_moved ?? 0).toLocaleString()} files`;
  }
  return '';
}

// Copies go from the first disk to the others; a repair fixes the first disk with the second's good copies
function runDisks(run) {
  if (run.command === 'sincronizar') {
    return run.volumes.join(' ⇄ ');
  }
  if (run.command === 'copiar' && run.volumes.length > 1) {
    return `${run.volumes[0]} → ${run.volumes.slice(1).join(' / ')}`;
  }
  if (run.command === 'reparar' && run.volumes.length > 1) {
    return `${run.volumes[1]} → ${run.volumes[0]} (repaired)`;
  }
  return run.volumes.join(' / ') || '—';
}

function RunsHistory() {
  const [runs, setRuns] = useState(null);
  const [error, setError] = useState(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let mounted = true;
    api.get('/catalog/runs', { params: { limit: 20 } })
      .then((response) => {
        if (mounted) {
          setRuns(response.data);
          setError(null);
        }
      })
      .catch((err) => mounted && setError(apiErrorMessage(err, 'Could not load the history')));
    return () => { mounted = false; };
  }, [reload]);

  return (
    <section className="card">
      <div className="catalog-section-head">
        <h3><History size={22} /> Recent runs</h3>
        <button type="button" className="btn btn-secondary catalog-copy" onClick={() => setReload((n) => n + 1)} title="Reload">
          <RefreshCw size={16} /> Refresh
        </button>
      </div>
      {error && <p className="catalog-warn">{error}</p>}
      {runs && runs.length === 0 && (
        <p className="catalog-empty">Nothing yet: every scan, comparison, coverage report, copy, repair and rename shows up here.</p>
      )}
      {runs && runs.length > 0 && (
        <div className="catalog-table-wrap">
          <table className="catalog-table catalog-runs">
            <thead>
              <tr>
                <th>Started</th>
                <th>Order</th>
                <th>Disks</th>
                <th>Took</th>
                <th>Result</th>
                <th>Numbers</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => {
                const [outcome, tone] = OUTCOMES[run.outcome] || [run.outcome, 'muted'];
                return (
                  <tr key={run.id}>
                    <td>{formatScanDate(run.started_at)}</td>
                    <td>{ORDER_NAMES[run.command] || run.command}</td>
                    <td>
                      {runDisks(run)}
                      {run.target && run.command !== 'renombrar' && (
                        <div className="catalog-muted catalog-small">{run.target}</div>
                      )}
                    </td>
                    <td>{formatDuration(run.seconds)}</td>
                    <td><span className={`catalog-badge ${tone}`}>{outcome}</span></td>
                    <td className="catalog-wrap">
                      {runNumbers(run)}
                      {run.report && <div className="catalog-muted catalog-small">CSV: {run.report}</div>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function DiskSelect({ value, onChange, names, placeholder }) {
  return (
    <select className="input" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{placeholder}</option>
      {names.map((name) => <option key={name} value={name}>{name}</option>)}
    </select>
  );
}

function CatalogCommands({ volumes: givenVolumes, showVolumes = true, showRuns = true }) {
  const [loadedVolumes, setLoadedVolumes] = useState([]);
  const [loadError, setLoadError] = useState(null);
  const [order, setOrder] = useState('escanear');
  const [form, setForm] = useState({
    path: '', disk: NEW_DISK, newName: '', role: 'archivo', threads: '', screenOn: false,
    diskA: '', diskB: '', inA: '', inB: '',
    coverageDisks: [], allFiles: false, singleCopy: true,
  });

  useEffect(() => {
    if (givenVolumes) {
      return undefined;
    }
    let mounted = true;
    api.get('/catalog/volumes')
      .then((response) => mounted && setLoadedVolumes(response.data))
      .catch((error) => mounted && setLoadError(apiErrorMessage(error, 'Could not load the catalogued disks')));
    return () => { mounted = false; };
  }, [givenVolumes]);

  const volumes = givenVolumes ?? loadedVolumes;
  const names = volumes.map((v) => v.name);
  const set = (changes) => setForm((current) => ({ ...current, ...changes }));
  const toggleCoverageDisk = (name) => set({
    coverageDisks: form.coverageDisks.includes(name)
      ? form.coverageDisks.filter((n) => n !== name)
      : names.filter((n) => n === name || form.coverageDisks.includes(n)),
  });

  const command = buildCommand(order, form);
  const current = ORDERS.find((o) => o.id === order);

  return (
    <div className="catalog-commands">
      {showVolumes && (
        <section className="card">
          <h3><HardDrive size={22} /> Catalogued disks</h3>
          {loadError ? <p className="catalog-warn">{loadError}</p> : <VolumesTable volumes={volumes} />}
        </section>
      )}

      <section className="card">
        <h3><Terminal size={22} /> catalog.py commands</h3>
        <div className="catalog-tabs" role="tablist">
          {ORDERS.map((o) => (
            <button
              key={o.id}
              type="button"
              role="tab"
              aria-selected={order === o.id}
              className={`catalog-tab${order === o.id ? ' active' : ''}`}
              onClick={() => setOrder(o.id)}
            >
              {o.label}
            </button>
          ))}
        </div>
        <p className="catalog-help">{current.help}</p>

        <div className="catalog-form">
          {order === 'escanear' && (
            <>
              <label>
                Drive or folder
                <input className="input" placeholder="E:\" value={form.path} onChange={(e) => set({ path: e.target.value })} />
              </label>
              <label>
                Disk
                <select className="input" value={form.disk} onChange={(e) => set({ disk: e.target.value })}>
                  <option value={NEW_DISK}>New disk (first scan)…</option>
                  {names.map((name) => <option key={name} value={name}>{name}</option>)}
                </select>
              </label>
              {form.disk === NEW_DISK && (
                <>
                  <label>
                    Name for the new disk
                    <input className="input" placeholder="WD 4TB azul" value={form.newName} onChange={(e) => set({ newName: e.target.value })} />
                  </label>
                  <label>
                    Role
                    <select className="input" value={form.role} onChange={(e) => set({ role: e.target.value })}>
                      {ROLES.map((role) => <option key={role} value={role}>{role}</option>)}
                    </select>
                  </label>
                </>
              )}
              <label>
                Files at a time
                <input
                  className="input"
                  type="number"
                  min="1"
                  max="32"
                  placeholder="default (8); 2-4 for a slow hard disk"
                  value={form.threads}
                  onChange={(e) => set({ threads: e.target.value })}
                />
              </label>
              <label className="catalog-check">
                <input type="checkbox" checked={form.screenOn} onChange={(e) => set({ screenOn: e.target.checked })} />
                Keep the screen on (only if the PC still sleeps when the screen turns off)
              </label>
            </>
          )}

          {order === 'comparar' && (
            <>
              <label>
                Disk A
                <DiskSelect value={form.diskA} onChange={(diskA) => set({ diskA })} names={names} placeholder="Choose a disk…" />
              </label>
              <label>
                Only this folder of A (optional)
                <input className="input" placeholder="Fotos" value={form.inA} onChange={(e) => set({ inA: e.target.value })} />
              </label>
              <label>
                Disk B
                <DiskSelect value={form.diskB} onChange={(diskB) => set({ diskB })} names={names} placeholder="Choose a disk…" />
              </label>
              <label>
                Only this folder of B (optional)
                <input className="input" placeholder="Backup\Fotos" value={form.inB} onChange={(e) => set({ inB: e.target.value })} />
              </label>
            </>
          )}

          {order === 'cobertura' && (
            <>
              <fieldset className="catalog-fieldset">
                <legend>Disks (none ticked = every disk except the &quot;trabajo&quot; ones)</legend>
                {names.map((name) => (
                  <label key={name} className="catalog-check">
                    <input type="checkbox" checked={form.coverageDisks.includes(name)} onChange={() => toggleCoverageDisk(name)} />
                    {name}
                  </label>
                ))}
              </fieldset>
              <label className="catalog-check">
                <input type="checkbox" checked={form.allFiles} onChange={(e) => set({ allFiles: e.target.checked })} />
                Also files that are not photos or videos
              </label>
            </>
          )}

          {order === 'estado' && (
            <>
              <label className="catalog-check">
                <input type="checkbox" checked={form.singleCopy} onChange={(e) => set({ singleCopy: e.target.checked })} />
                Save a CSV with the photos that are on a single disk
              </label>
              {form.singleCopy && (
                <label className="catalog-check">
                  <input type="checkbox" checked={form.allFiles} onChange={(e) => set({ allFiles: e.target.checked })} />
                  Also videos and other files
                </label>
              )}
            </>
          )}
        </div>

        <p className="catalog-hint">Open a console in the <code>backend</code> folder and paste:</p>
        <div className="catalog-command">
          <code>{command}</code>
          <CopyButton text={command} />
        </div>
      </section>

      {showRuns && <RunsHistory />}
    </div>
  );
}

export default CatalogCommands;
