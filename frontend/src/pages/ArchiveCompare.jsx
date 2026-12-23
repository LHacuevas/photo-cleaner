import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle, ArrowLeft, ArrowLeftRight, CheckCheck, CheckCircle2, ChevronDown, ChevronRight, Copy as CopyIcon,
  FileWarning, Film, LayoutGrid, List, Play, Wrench,
} from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { useToast } from '../components/Toast';
import CatalogPhotoCompare from '../components/CatalogPhotoCompare';
import CatalogCopyDialog from '../components/CatalogCopyDialog';
import CatalogRenameDialog from '../components/CatalogRenameDialog';
import OpenInExplorer from '../components/OpenInExplorer';
import CatalogRepairDialog from '../components/CatalogRepairDialog';
import { formatFileSize, isVideoPath } from '../utils/format';
import './Archive.css';
import './ArchiveCompare.css';

const FILES_SHOWN = 300;

function size(bytes) {
  return bytes ? formatFileSize(bytes) : '—';
}

function problems(node) {
  return node.empty + node.damaged + node.unreadable;
}

function differences(node) {
  return node.only + problems(node) + node.gone;
}

const SORTS = {
  differences: { label: 'Differences', compare: (a, b) => differences(b) - differences(a) || b.files - a.files },
  name: { label: 'Name', compare: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }) },
  size: { label: 'Space', compare: (a, b) => b.bytes - a.bytes },
};

// The kinds of file the comparison can be narrowed to (as in the catalog)
const KINDS = { photo: 'Photos', video: 'Videos', other: 'Other files' };

function withKind(params, kind) {
  return kind ? { ...params, kind } : params;
}

const SITUATIONS = {
  both: { label: 'on both', tone: 'good' },
  only: { label: 'only here', tone: 'critical' },
  empty: { label: 'empty (0 bytes)', tone: 'warning' },
  damaged: { label: 'does not open', tone: 'warning' },
  unreadable: { label: 'unreadable', tone: 'warning' },
  gone: { label: 'gone since last scan', tone: 'none' },
};

function MatchBar({ node, nameB }) {
  const parts = [
    { key: 'both', count: node.both, tone: 'good', label: `on ${nameB} too` },
    { key: 'only', count: node.only, tone: 'critical', label: 'only here' },
    { key: 'problems', count: problems(node), tone: 'warning', label: 'empty, damaged or unreadable' },
  ].filter((part) => part.count);
  const total = parts.reduce((sum, part) => sum + part.count, 0);
  if (!total) {
    return <span className="archive-muted">—</span>;
  }
  const title = parts.map((p) => `${p.count.toLocaleString()} ${p.label} (${Math.round((100 * p.count) / total)}%)`)
    .join('\n');
  return (
    <div className="copies-bar" title={title}>
      {parts.map((part) => (
        <span key={part.key} className={`copies-segment tone-${part.tone}`} style={{ flexGrow: part.count }} />
      ))}
    </div>
  );
}

// Where a file is, seen from the folder whose files are listed ('' when it is in that folder itself)
function subfolder(file, folder) {
  const dir = file.rel_path.slice(0, file.rel_path.lastIndexOf('/') + 1).replace(/\/$/, '');
  if (dir === folder) {
    return '';
  }
  return folder ? dir.slice(folder.length + 1) : dir;
}

// The groups the file list can be narrowed to, the most urgent first
const FILE_GROUPS = [
  { key: 'only', label: 'Only here', match: (f) => f.situation === 'only' },
  { key: 'problems', label: 'Empty or damaged', match: (f) => ['empty', 'damaged', 'unreadable'].includes(f.situation) },
  { key: 'gone', label: 'Gone', match: (f) => f.situation === 'gone' },
  { key: 'both', label: 'Fine', match: (f) => f.situation === 'both' },
];

function FileList({ folder, files, nameA, nameB, connected, everything, onEverything }) {
  const [view, setView] = useState('photos');
  const [viewing, setViewing] = useState(null); // index of the photo open side by side
  const [group, setGroup] = useState(null);     // null: the first group that has files

  if (files === null) {
    return <div className="compare-files archive-muted">Loading…</div>;
  }
  const groups = FILE_GROUPS
    .map((g) => ({ ...g, files: files.filter(g.match) }))
    .filter((g) => g.files.length);
  const current = groups.find((g) => g.key === group) || groups[0];
  const listed = current ? current.files : [];
  const shown = listed.slice(0, FILES_SHOWN);
  return (
    <div className="compare-files">
      <div className="compare-files-bar">
        <span className="archive-muted">
          {files.length.toLocaleString()} file{files.length === 1 ? '' : 's'}
          {' '}({size(files.reduce((sum, f) => sum + (f.size || 0), 0))}) in this folder and its subfolders
          {' '}· click one to see it next to the copy on {nameB}
          {!connected[nameA] && ` · «${nameA}» is not connected: thumbnails only`}
        </span>
        <span className="compare-files-views">
          {groups.map((g) => (
            <button
              key={g.key}
              type="button"
              className={`archive-chip${current?.key === g.key ? ' active' : ''}`}
              onClick={() => {
                setGroup(g.key);
                setViewing(null);
              }}
            >
              {g.label} ({g.files.length.toLocaleString()} · {size(g.files.reduce((sum, f) => sum + (f.size || 0), 0))})
            </button>
          ))}
          <span className="compare-files-sep" />
          <button
            type="button"
            className={`archive-chip${view === 'photos' ? ' active' : ''}`}
            onClick={() => setView('photos')}
          >
            <LayoutGrid size={14} /> Photos
          </button>
          <button
            type="button"
            className={`archive-chip${view === 'list' ? ' active' : ''}`}
            onClick={() => setView('list')}
          >
            <List size={14} /> List
          </button>
        </span>
      </div>
      {files.length === 0 && (
        <p className="archive-muted">Every file of this folder and its subfolders is fine on {nameB}.</p>
      )}
      {files.length > 0 && view === 'photos' && (
        <div className="compare-grid">
          {shown.map((file, index) => {
            const situation = SITUATIONS[file.situation];
            return (
              <button
                key={file.rel_path}
                type="button"
                className="compare-card"
                onClick={() => setViewing(index)}
                title={`${file.rel_path}${file.note ? `\n${file.note}` : ''}`}
              >
                <span className="compare-thumb">
                  {file.sha256 && file.size ? (
                    <img
                      src={catalogImages.thumb(file.sha256)}
                      alt=""
                      loading="lazy"
                      onError={(e) => { e.currentTarget.style.visibility = 'hidden'; }}
                    />
                  ) : null}
                  {isVideoPath(file.rel_path) && <span className="compare-video-badge"><Play size={14} /></span>}
                </span>
                <span className="compare-card-name">{file.rel_path.split('/').pop()}</span>
                <span className="compare-card-folder" title={file.rel_path}>
                  {subfolder(file, folder)}
                </span>
                <span className="compare-card-size">{size(file.size)}</span>
                <span className="legend-item compare-card-meta">
                  <span className={`legend-swatch tone-${situation.tone}`} />
                  {file.situation === 'only' && file.other_path ? `other version on ${nameB}` : situation.label}
                </span>
              </button>
            );
          })}
        </div>
      )}
      {files.length > 0 && view === 'list' && (
        <table>
          <thead>
            <tr>
              <th>File</th>
              <th className="num">Size</th>
              <th>Here</th>
              <th>On {nameB}</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((file, index) => {
              const situation = SITUATIONS[file.situation];
              return (
                <tr key={file.rel_path} className="compare-file-row" onClick={() => setViewing(index)}>
                  <td className="compare-file-name" title={file.rel_path}>
                    {file.rel_path.split('/').pop()}
                    {file.duplicate && <span className="compare-dup" title="Another file of this disk has the same content">duplicate</span>}
                    {subfolder(file, folder) && <div className="archive-muted">{subfolder(file, folder)}</div>}
                  </td>
                  <td className="num">{size(file.size)}</td>
                  <td>
                    <span className="legend-item">
                      <span className={`legend-swatch tone-${situation.tone}`} />
                      {situation.label}
                    </span>
                  </td>
                  <td className="compare-note">
                    {file.situation === 'both' ? file.other_path : file.note || '—'}
                    {file.situation === 'only' && file.other_path && (
                      <div className="archive-muted" title={file.other_path}>{file.other_path}</div>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {listed.length > FILES_SHOWN && (
        <p className="archive-muted">… and {listed.length - FILES_SHOWN} more (the CSV of «comparar» has them all).</p>
      )}
      <label className="archive-check">
        <input type="checkbox" checked={everything} onChange={(e) => onEverything(e.target.checked)} />
        Also the files that are fine (and where they are on {nameB})
      </label>
      {viewing !== null && (
        <CatalogPhotoCompare
          files={shown}
          index={viewing}
          nameA={nameA}
          nameB={nameB}
          connected={connected}
          onIndex={setViewing}
          onClose={() => setViewing(null)}
        />
      )}
    </div>
  );
}

function ArchiveCompare() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const [volumes, setVolumes] = useState([]);
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState(() => new Set(['']));
  const [sort, setSort] = useState('differences');
  const [onlyDifferent, setOnlyDifferent] = useState(true);
  const [openFiles, setOpenFiles] = useState(null); // { path, everything, files }
  const [copying, setCopying] = useState(null);       // the folder whose copy dialog is open
  const [renaming, setRenaming] = useState(null);     // the folder whose rename dialog is open
  const [repairing, setRepairing] = useState(null);   // the folder whose repair dialog is open
  const [validating, setValidating] = useState(null);

  const backups = volumes.filter((v) => v.role !== 'trabajo');
  const a = searchParams.get('a') || backups[0]?.name || volumes[0]?.name || '';
  const b = searchParams.get('b') || [...backups, ...volumes].find((v) => v.name !== a)?.name || '';
  const kind = KINDS[searchParams.get('kind')] ? searchParams.get('kind') : undefined;

  const loadVolumes = useCallback((refresh = false) => (
    catalogAPI.volumes(refresh)
      .then((response) => setVolumes(response.data))
      .catch((error) => toast.error(apiErrorMessage(error, 'Cannot load the catalogued disks')))
  ), [toast]);

  useEffect(() => {
    loadVolumes();
  }, [loadVolumes]);

  // After copying, renaming or validating: the same view, with the new numbers
  const refresh = useCallback(async () => {
    loadVolumes(true);
    try {
      const response = await catalogAPI.compare(a, b, kind);
      const data = response.data;
      setResult({ ...data, byPath: new Map(data.folders.map((f) => [f.path, f])) });
      setOpenFiles(null);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot compare these disks'));
    }
  }, [a, b, kind, loadVolumes, toast]);

  const validate = async (node) => {
    setValidating(node.path);
    try {
      const response = await catalogAPI.validate(a, b, node.path);
      toast.success(`Validated: «${node.name}» on ${a} and «${response.data.partner || '(root)'}» on ${b}`);
      await refresh();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot validate this folder'));
    } finally {
      setValidating(null);
    }
  };

  useEffect(() => {
    if (!a || !b || a === b) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    setResult(null);
    setOpenFiles(null);
    catalogAPI.compare(a, b, kind)
      .then((response) => {
        if (cancelled) {
          return;
        }
        const data = response.data;
        const byPath = new Map(data.folders.map((f) => [f.path, f]));
        // Go down while a folder holds just one subfolder ("Fotos"): that level says nothing
        const open = new Set(['']);
        let node = byPath.get('');
        while (node && node.children.length === 1 && node.own_files === 0) {
          node = byPath.get(node.children[0]);
          open.add(node.path);
        }
        setExpanded(open);
        setResult({ ...data, byPath });
      })
      .catch((error) => !cancelled && toast.error(apiErrorMessage(error, 'Cannot compare these disks')))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [a, b, kind, toast]);

  const root = result?.byPath.get('');
  const connected = useMemo(() => Object.fromEntries(volumes.map((v) => [v.name, v.connected])), [volumes]);

  const rows = useMemo(() => {
    if (!root) {
      return [];
    }
    const list = [];
    const visit = (node, depth) => {
      list.push({ node, depth });
      if (!expanded.has(node.path)) {
        return;
      }
      node.children
        .map((path) => result.byPath.get(path))
        .filter((child) => !onlyDifferent || differences(child) > 0)
        .sort(SORTS[sort].compare)
        .forEach((child) => visit(child, depth + 1));
    };
    visit(root, 0);
    return list;
  }, [result, root, expanded, sort, onlyDifferent]);

  const toggle = (path) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(path)) {
        next.delete(path);
      } else {
        next.add(path);
      }
      return next;
    });
  };

  const loadFiles = async (path, everything) => {
    setOpenFiles({ path, everything, files: null });
    try {
      const response = await catalogAPI.compareFiles(a, b, path, everything, true, kind);
      setOpenFiles((current) => (current?.path === path ? { path, everything, files: response.data } : current));
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot list the files of this folder'));
      setOpenFiles(null);
    }
  };

  const showFiles = (path) => {
    if (openFiles?.path === path) {
      setOpenFiles(null);
    } else {
      loadFiles(path, false);
    }
  };

  const choose = (side, name) => {
    // Choosing on one side the disk shown on the other swaps them
    const current = { a, b };
    const other = side === 'a' ? 'b' : 'a';
    const next = { ...current, [side]: name };
    if (name === current[other]) {
      next[other] = current[side];
    }
    setSearchParams(withKind(next, kind));
  };

  const onlyPct = root && root.files ? (100 * root.only) / root.files : 0;

  return (
    <div className="archive-page archive-wide">
      <div className="header">
        <div className="archive-title">
          <button type="button" className="btn btn-secondary archive-back" onClick={() => navigate('/archive')}>
            <ArrowLeft size={18} />
          </button>
          <h1>Compare disks</h1>
        </div>
      </div>

      <div className="archive-content">
        <div className="compare-pickers">
          <label>
            <span className="archive-muted">Disk</span>
            <select className="input" value={a} onChange={(e) => choose('a', e.target.value)}>
              {volumes.map((v) => (
                <option key={v.name} value={v.name}>{v.name}{v.connected ? ` — connected (${v.root})` : ''}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setSearchParams(withKind({ a: b, b: a }, kind))}
            title="Swap: see what the other disk has that this one lacks"
            disabled={!a || !b}
          >
            <ArrowLeftRight size={18} />
          </button>
          <label>
            <span className="archive-muted">compared with</span>
            <select className="input" value={b} onChange={(e) => choose('b', e.target.value)}>
              {volumes.map((v) => (
                <option key={v.name} value={v.name}>{v.name}{v.connected ? ` — connected (${v.root})` : ''}</option>
              ))}
            </select>
          </label>
          <label>
            <span className="archive-muted">files</span>
            <select
              className="input"
              value={kind || ''}
              onChange={(e) => setSearchParams(withKind({ a, b }, e.target.value || undefined))}
            >
              <option value="">All</option>
              {Object.entries(KINDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <p className="archive-muted compare-explain">
            By content, whatever the folder or file name. The folders are those of <strong>{a}</strong>; swap the
            disks to see what <strong>{b}</strong> has that {a} lacks.
          </p>
        </div>

        {volumes.length > 0 && volumes.length < 2 && (
          <div className="card archive-empty"><p>Catalogue a second disk to compare.</p></div>
        )}

        {loading && (
          <div className="compare-loading">
            <div className="spinner"></div>
            <span className="archive-muted">Comparing every file of both disks (a few seconds the first time)…</span>
          </div>
        )}

        {root && (
          <>
            <div className="archive-summary">
              <div className="archive-tile">
                <div className="archive-tile-label">Files on {result.a}</div>
                <div className="archive-tile-value">{root.files.toLocaleString()}</div>
                <div className="archive-tile-detail">{size(root.bytes)}</div>
              </div>
              <div className="archive-tile">
                <div className="archive-tile-label">Also on {result.b}</div>
                <div className="archive-tile-value">
                  {root.files ? `${Math.floor((1000 * root.both) / root.files) / 10}%` : '—'}
                </div>
                <div className="archive-tile-detail">{root.both.toLocaleString()} files, anywhere on the disk</div>
                <MatchBar node={root} nameB={result.b} />
              </div>
              <div className="archive-tile">
                <div className="archive-tile-label">Only on {result.a}</div>
                <div className="archive-tile-value">{root.only.toLocaleString()}</div>
                <div className="archive-tile-detail">
                  {size(root.only_bytes)} · {onlyPct < 1 && onlyPct > 0 ? '<1' : Math.round(onlyPct)}% of the files
                  {root.versions > 0 && ` · ${root.versions.toLocaleString()} with another version of the photo on ${result.b}`}
                </div>
              </div>
              <div className="archive-tile">
                <div className="archive-tile-label">Empty, damaged or unreadable</div>
                <div className="archive-tile-value">{problems(root).toLocaleString()}</div>
                <div className="archive-tile-detail">
                  {root.empty.toLocaleString()} empty · {root.damaged.toLocaleString()} do not open
                  {root.unreadable > 0 && ` · ${root.unreadable.toLocaleString()} unreadable`}
                  <br />
                  {root.recoverable.toLocaleString()} with a good file of the same name on {result.b}
                </div>
              </div>
              <div className="archive-tile">
                <div className="archive-tile-label">Repeated copies on {result.a}</div>
                <div className="archive-tile-value">{root.duplicates.toLocaleString()}</div>
                <div className="archive-tile-detail">extra copies of a content already in another folder</div>
              </div>
            </div>

            <div className="archive-toolbar">
              <div className="archive-legend">
                <span className="legend-item"><span className="legend-swatch tone-good" />on {result.b} too</span>
                <span className="legend-item"><span className="legend-swatch tone-critical" />only on {result.a}</span>
                <span className="legend-item">
                  <span className="legend-swatch tone-warning" />empty, damaged or unreadable
                </span>
              </div>
              <div className="archive-controls">
                <label className="archive-check">
                  <input type="checkbox" checked={onlyDifferent} onChange={(e) => setOnlyDifferent(e.target.checked)} />
                  Only folders with differences
                </label>
                <span className="archive-muted">Sort:</span>
                {Object.entries(SORTS).map(([key, { label }]) => (
                  <button
                    key={key}
                    type="button"
                    className={`archive-chip${sort === key ? ' active' : ''}`}
                    onClick={() => setSort(key)}
                  >
                    {label}
                  </button>
                ))}
                <button
                  type="button"
                  className="archive-chip"
                  onClick={() => setExpanded(new Set(result.folders.filter((f) => f.children.length).map((f) => f.path)))}
                >
                  Expand all
                </button>
                <button type="button" className="archive-chip" onClick={() => setExpanded(new Set(['']))}>Collapse</button>
              </div>
            </div>

            <div className="archive-table" role="treegrid" aria-label={`Folders of ${result.a} compared with ${result.b}`}>
              <div className="archive-row compare-row archive-head" role="row">
                <span role="columnheader">Folder of {result.a}</span>
                <span role="columnheader" className="num">Files</span>
                <span role="columnheader" className="num">Size</span>
                <span role="columnheader">On {result.b}?</span>
                <span role="columnheader" className="num">Only here</span>
                <span role="columnheader" className="num">Problems</span>
                <span role="columnheader">Its content on {result.b} is in</span>
                <span role="columnheader" />
              </div>
              {rows.map(({ node, depth }) => {
                const missingWhole = node.files > 0 && node.both === 0 && node.only > 0;
                // Its own files (not those of its subfolders) are all missing on B, while its subfolders are there
                const ownMissing = !missingWhole && node.children.length > 0 && node.own_only > 0
                  && node.own_only === node.own_files;
                const onlyTitle = node.only && node.children.length
                  ? `${node.own_only.toLocaleString()} (${size(node.own_only_bytes)}) in this folder itself, `
                    + `${(node.only - node.own_only).toLocaleString()} (${size(node.only_bytes - node.own_only_bytes)}) `
                    + 'in its subfolders'
                  : undefined;
                // The same folder should have the same name on every disk. Only offered when its pair sits
                // where its parent went (not when its content is spread, or inside a subfolder there)
                const partnerName = node.partner ? node.partner.split('/').pop() : null;
                const parentPartner = node.parent === '' ? '' : result.byPath.get(node.parent)?.partner;
                let inside = null;
                if (node.path && node.partner && node.partner_files === node.both && parentPartner != null) {
                  if (parentPartner === '') {
                    inside = node.partner;
                  } else if (node.partner.startsWith(`${parentPartner}/`)) {
                    inside = node.partner.slice(parentPartner.length + 1);
                  }
                }
                const renamed = inside !== null && !inside.includes('/')
                  && partnerName.toLowerCase() !== node.name.toLowerCase();
                return (
                  <Fragment key={node.path}>
                    <div
                      role="row"
                      aria-level={depth + 1}
                      aria-expanded={node.children.length ? expanded.has(node.path) : undefined}
                      className={`archive-row compare-row${differences(node) === 0 ? ' is-reviewed' : ''}`}
                    >
                      <span className="archive-name" style={{ paddingLeft: `${depth * 1.1}rem` }}>
                        {node.children.length ? (
                          <button
                            type="button"
                            className="archive-expand"
                            onClick={() => toggle(node.path)}
                            aria-label={expanded.has(node.path) ? 'Collapse' : 'Expand'}
                          >
                            {expanded.has(node.path) ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                          </button>
                        ) : (
                          <span className="archive-expand" />
                        )}
                        <span className="archive-folder" title={node.path || node.name}>{node.name}</span>
                        <OpenInExplorer
                          volume={result.a}
                          path={node.path}
                          connected={connected[result.a]}
                          className="compare-open"
                        />
                        {renamed && (
                          <button
                            type="button"
                            className="compare-renamed"
                            title={`On ${result.b} this folder is called «${partnerName}». Click to give both the same name.`}
                            onClick={() => setRenaming(node)}
                          >
                            name differs
                          </button>
                        )}
                        {node.gone > 0 && (
                          <span className="archive-problem" title={`${node.gone} files are gone since the last scan`}>
                            <AlertTriangle size={14} />
                          </span>
                        )}
                      </span>
                      <span className="num">{node.files.toLocaleString()}</span>
                      <span className="num">{size(node.bytes)}</span>
                      <span><MatchBar node={node} nameB={result.b} /></span>
                      <span className={`num${node.only ? ' compare-only' : ''}`} title={onlyTitle}>
                        {node.only ? (
                          <>
                            {node.only.toLocaleString()}
                            <div className="compare-only-size">{size(node.only_bytes)}</div>
                          </>
                        ) : '—'}
                      </span>
                      <span
                        className="num"
                        title={problems(node) ? `${node.empty} empty, ${node.damaged} do not open, ${node.unreadable} unreadable`
                          + ` · ${node.recoverable} with a good file of the same name on ${result.b}` : undefined}
                      >
                        {problems(node) ? (
                          <>
                            {problems(node).toLocaleString()}
                            <div className="compare-only-size">
                              {/* Empty files have no size: say what they are instead of "0 B" */}
                              {node.problem_bytes > 0 && size(node.problem_bytes)}
                              {node.problem_bytes > 0 && node.empty > 0 && ' · '}
                              {node.empty > 0 && (node.empty === problems(node) ? 'empty' : `${node.empty.toLocaleString()} empty`)}
                            </div>
                          </>
                        ) : '—'}
                      </span>
                      <span className="compare-partner" title={node.partner ?? undefined}>
                        {node.partner !== null && !missingWhole && (
                          <OpenInExplorer
                            volume={result.b}
                            path={node.partner}
                            connected={connected[result.b]}
                            className="compare-open"
                          />
                        )}
                        {ownMissing && (
                          <span
                            className="compare-missing"
                            title={`Its ${node.own_files.toLocaleString()} own files (${size(node.own_only_bytes)}) are not `
                              + `on ${result.b}; what follows is where its subfolders are`}
                          >
                            <FileWarning size={14} /> {node.own_files.toLocaleString()} own files missing ·
                          </span>
                        )}
                        {missingWhole ? (
                          <span className="compare-missing"><FileWarning size={14} /> not on {result.b}</span>
                        ) : node.partner !== null ? (
                          <>
                            {node.partner === node.path
                              ? <span className="archive-muted">same path</span>
                              : node.partner || '(root)'}
                            {node.partner_files < node.both && (
                              <span
                                className="archive-muted"
                                title={`${node.both - node.partner_files} of its files on ${result.b} are elsewhere`}
                              >
                                {' '}· {Math.floor((100 * node.partner_files) / node.both)}%
                              </span>
                            )}
                          </>
                        ) : node.partner_scattered ? (
                          <span className="archive-muted">spread over several folders</span>
                        ) : (
                          <span className="archive-muted">—</span>
                        )}
                      </span>
                      <span className="archive-actions">
                        {node.only > 0 && (
                          <button
                            type="button"
                            className="archive-chip"
                            onClick={() => setCopying(node)}
                            title={`Copy to ${result.b} (or other disks) what they lack of this folder: about `
                              + `${size(node.only_bytes)} (the exact figure is in the next step)`
                              + (kind ? `. Only the ${KINDS[kind].toLowerCase()}, as filtered` : '')}
                          >
                            <CopyIcon size={14} />
                            Copy · {size(node.only_bytes)}
                          </button>
                        )}
                        {problems(node) > 0 && (
                          <button
                            type="button"
                            className="archive-chip"
                            onClick={() => setRepairing(node)}
                            title={`Replace its ${problems(node)} empty or damaged files with the good copy of `
                              + `${result.b}, or clean them up`
                              + (kind ? `. Only the ${KINDS[kind].toLowerCase()}, as filtered` : '')}
                          >
                            <Wrench size={14} />
                            Repair · {problems(node).toLocaleString()}
                          </button>
                        )}
                        {node.reviewed && node.partner_reviewed ? (
                          <span className="compare-validated" title={`Reviewed on ${result.a} and on ${result.b}`}>
                            <CheckCircle2 size={14} /> validated
                          </span>
                        ) : differences(node) === 0 && node.files > 0 && node.partner !== null
                          && node.partner_files === node.both && (
                          <button
                            type="button"
                            className="archive-chip"
                            disabled={validating !== null}
                            onClick={() => validate(node)}
                            title={`Same content on both: mark this folder and «${node.partner || '(root)'}» on ${result.b} as reviewed`}
                          >
                            <CheckCheck size={14} />
                            Validate
                          </button>
                        )}
                        {kind === 'video' && node.files > 0 && connected[result.a] && (
                          <button
                            type="button"
                            className="archive-chip"
                            onClick={() => navigate(`/archive/videos?${new URLSearchParams({ volume: result.a, path: node.path })}`)}
                            title="Find the heavy videos of this folder and make them smaller, choosing one by one"
                          >
                            <Film size={14} />
                            Reduce
                          </button>
                        )}
                        {node.files > 0 && (
                          <button
                            type="button"
                            className={`archive-chip${openFiles?.path === node.path ? ' active' : ''}`}
                            onClick={() => showFiles(node.path)}
                            title="The files of this folder and its subfolders that are not fine on the other disk"
                          >
                            <List size={14} />
                            Files
                          </button>
                        )}
                      </span>
                    </div>
                    {openFiles?.path === node.path && (
                      <FileList
                        key={`${result.a}|${node.path}`}
                        folder={node.path}
                        files={openFiles.files}
                        nameA={result.a}
                        nameB={result.b}
                        connected={connected}
                        everything={openFiles.everything}
                        onEverything={(value) => loadFiles(node.path, value)}
                      />
                    )}
                  </Fragment>
                );
              })}
            </div>
          </>
        )}

        {copying && (
          <CatalogCopyDialog
            source={result.a}
            folder={copying.path}
            folderName={copying.name}
            defaultTarget={result.b}
            volumes={volumes}
            kind={kind}
            kindLabel={kind && KINDS[kind].toLowerCase()}
            onClose={() => setCopying(null)}
            onDone={refresh}
          />
        )}
        {repairing && (
          <CatalogRepairDialog
            disk={result.a}
            folder={repairing.path}
            folderName={repairing.name}
            defaultSource={result.b}
            volumes={volumes}
            kind={kind}
            kindLabel={kind && KINDS[kind].toLowerCase()}
            onClose={() => setRepairing(null)}
            onDone={refresh}
          />
        )}
        {renaming && (
          <CatalogRenameDialog
            a={result.a}
            b={result.b}
            path={renaming.path}
            name={renaming.name}
            partner={renaming.partner}
            volumes={volumes}
            onClose={() => setRenaming(null)}
            onDone={refresh}
          />
        )}
      </div>
    </div>
  );
}

export default ArchiveCompare;
