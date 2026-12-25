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
  differences: { label: 'Diferencias', compare: (a, b) => differences(b) - differences(a) || b.files - a.files },
  name: { label: 'Nombre', compare: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }) },
  size: { label: 'Espacio', compare: (a, b) => b.bytes - a.bytes },
};

// The kinds of file the comparison can be narrowed to (as in the catalog)
const KINDS = { photo: 'Fotos', video: 'Vídeos', other: 'Otros archivos' };

function withKind(params, kind) {
  return kind ? { ...params, kind } : params;
}

const SITUATIONS = {
  both: { label: 'en los dos', tone: 'good' },
  only: { label: 'solo aquí', tone: 'critical' },
  empty: { label: 'vacío (0 bytes)', tone: 'warning' },
  damaged: { label: 'no se abre', tone: 'warning' },
  unreadable: { label: 'no se puede leer', tone: 'warning' },
  gone: { label: 'desaparecido desde el último escaneo', tone: 'none' },
};

function MatchBar({ node, nameB }) {
  const parts = [
    { key: 'both', count: node.both, tone: 'good', label: `también en ${nameB}` },
    { key: 'only', count: node.only, tone: 'critical', label: 'solo aquí' },
    { key: 'problems', count: problems(node), tone: 'warning', label: 'vacíos, dañados o ilegibles' },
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
  { key: 'only', label: 'Solo aquí', match: (f) => f.situation === 'only' },
  { key: 'problems', label: 'Vacíos o dañados', match: (f) => ['empty', 'damaged', 'unreadable'].includes(f.situation) },
  { key: 'gone', label: 'Desaparecidos', match: (f) => f.situation === 'gone' },
  { key: 'both', label: 'Bien', match: (f) => f.situation === 'both' },
];

function FileList({ folder, files, nameA, nameB, connected, everything, onEverything }) {
  const [view, setView] = useState('photos');
  const [viewing, setViewing] = useState(null); // index of the photo open side by side
  const [group, setGroup] = useState(null);     // null: the first group that has files

  if (files === null) {
    return <div className="compare-files archive-muted">Cargando…</div>;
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
          {files.length.toLocaleString()} archivo{files.length === 1 ? '' : 's'}
          {' '}({size(files.reduce((sum, f) => sum + (f.size || 0), 0))}) en esta carpeta y sus subcarpetas
          {' '}· haz clic en uno para verlo junto a la copia de {nameB}
          {!connected[nameA] && ` · «${nameA}» no está conectado: solo miniaturas`}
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
            <LayoutGrid size={14} /> Fotos
          </button>
          <button
            type="button"
            className={`archive-chip${view === 'list' ? ' active' : ''}`}
            onClick={() => setView('list')}
          >
            <List size={14} /> Lista
          </button>
        </span>
      </div>
      {files.length === 0 && (
        <p className="archive-muted">Todos los archivos de esta carpeta y sus subcarpetas están bien en {nameB}.</p>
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
                  {file.situation === 'only' && file.other_path ? `otra versión en ${nameB}` : situation.label}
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
              <th>Archivo</th>
              <th className="num">Tamaño</th>
              <th>Aquí</th>
              <th>En {nameB}</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((file, index) => {
              const situation = SITUATIONS[file.situation];
              return (
                <tr key={file.rel_path} className="compare-file-row" onClick={() => setViewing(index)}>
                  <td className="compare-file-name" title={file.rel_path}>
                    {file.rel_path.split('/').pop()}
                    {file.duplicate && <span className="compare-dup" title="Otro archivo de este disco tiene el mismo contenido">duplicado</span>}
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
        <p className="archive-muted">… y {listed.length - FILES_SHOWN} más (el CSV de «comparar» los tiene todos).</p>
      )}
      <label className="archive-check">
        <input type="checkbox" checked={everything} onChange={(e) => onEverything(e.target.checked)} />
        También los archivos que están bien (y dónde están en {nameB})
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
      .catch((error) => toast.error(apiErrorMessage(error, 'No se pueden cargar los discos catalogados')))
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
      toast.error(apiErrorMessage(error, 'No se pueden comparar estos discos'));
    }
  }, [a, b, kind, loadVolumes, toast]);

  const validate = async (node) => {
    setValidating(node.path);
    try {
      const response = await catalogAPI.validate(a, b, node.path);
      toast.success(`Validada: «${node.name}» en ${a} y «${response.data.partner || '(raíz)'}» en ${b}`);
      await refresh();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se puede validar esta carpeta'));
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
      .catch((error) => !cancelled && toast.error(apiErrorMessage(error, 'No se pueden comparar estos discos')))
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
      toast.error(apiErrorMessage(error, 'No se pueden listar los archivos de esta carpeta'));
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
          <h1>Comparar discos</h1>
        </div>
      </div>

      <div className="archive-content">
        <div className="compare-pickers">
          <label>
            <span className="archive-muted">Disco</span>
            <select className="input" value={a} onChange={(e) => choose('a', e.target.value)}>
              {volumes.map((v) => (
                <option key={v.name} value={v.name}>{v.name}{v.connected ? ` — conectado (${v.root})` : ''}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setSearchParams(withKind({ a: b, b: a }, kind))}
            title="Intercambiar: ver qué tiene el otro disco que le falta a este"
            disabled={!a || !b}
          >
            <ArrowLeftRight size={18} />
          </button>
          <label>
            <span className="archive-muted">comparado con</span>
            <select className="input" value={b} onChange={(e) => choose('b', e.target.value)}>
              {volumes.map((v) => (
                <option key={v.name} value={v.name}>{v.name}{v.connected ? ` — conectado (${v.root})` : ''}</option>
              ))}
            </select>
          </label>
          <label>
            <span className="archive-muted">archivos</span>
            <select
              className="input"
              value={kind || ''}
              onChange={(e) => setSearchParams(withKind({ a, b }, e.target.value || undefined))}
            >
              <option value="">Todos</option>
              {Object.entries(KINDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <p className="archive-muted compare-explain">
            Por contenido, se llamen como se llamen la carpeta y el archivo. Las carpetas son las de <strong>{a}</strong>;
            intercambia los discos para ver qué tiene <strong>{b}</strong> que le falta a {a}.
          </p>
        </div>

        {volumes.length > 0 && volumes.length < 2 && (
          <div className="card archive-empty"><p>Cataloga un segundo disco para comparar.</p></div>
        )}

        {loading && (
          <div className="compare-loading">
            <div className="spinner"></div>
            <span className="archive-muted">Comparando todos los archivos de los dos discos (la primera vez, unos segundos)…</span>
          </div>
        )}

        {root && (
          <>
            <div className="archive-summary">
              <div className="archive-tile">
                <div className="archive-tile-label">Archivos en {result.a}</div>
                <div className="archive-tile-value">{root.files.toLocaleString()}</div>
                <div className="archive-tile-detail">{size(root.bytes)}</div>
              </div>
              <div className="archive-tile">
                <div className="archive-tile-label">También en {result.b}</div>
                <div className="archive-tile-value">
                  {root.files ? `${Math.floor((1000 * root.both) / root.files) / 10}%` : '—'}
                </div>
                <div className="archive-tile-detail">{root.both.toLocaleString()} archivos, en cualquier sitio del disco</div>
                <MatchBar node={root} nameB={result.b} />
              </div>
              <div className="archive-tile">
                <div className="archive-tile-label">Solo en {result.a}</div>
                <div className="archive-tile-value">{root.only.toLocaleString()}</div>
                <div className="archive-tile-detail">
                  {size(root.only_bytes)} · {onlyPct < 1 && onlyPct > 0 ? '<1' : Math.round(onlyPct)}% de los archivos
                  {root.versions > 0 && ` · ${root.versions.toLocaleString()} con otra versión de la foto en ${result.b}`}
                </div>
              </div>
              <div className="archive-tile">
                <div className="archive-tile-label">Vacíos, dañados o ilegibles</div>
                <div className="archive-tile-value">{problems(root).toLocaleString()}</div>
                <div className="archive-tile-detail">
                  {root.empty.toLocaleString()} vacíos · {root.damaged.toLocaleString()} no se abren
                  {root.unreadable > 0 && ` · ${root.unreadable.toLocaleString()} ilegibles`}
                  <br />
                  {root.recoverable.toLocaleString()} con un archivo bueno del mismo nombre en {result.b}
                </div>
              </div>
              <div className="archive-tile">
                <div className="archive-tile-label">Copias repetidas en {result.a}</div>
                <div className="archive-tile-value">{root.duplicates.toLocaleString()}</div>
                <div className="archive-tile-detail">copias de más de un contenido que ya está en otra carpeta</div>
              </div>
            </div>

            <div className="archive-toolbar">
              <div className="archive-legend">
                <span className="legend-item"><span className="legend-swatch tone-good" />también en {result.b}</span>
                <span className="legend-item"><span className="legend-swatch tone-critical" />solo en {result.a}</span>
                <span className="legend-item">
                  <span className="legend-swatch tone-warning" />vacíos, dañados o ilegibles
                </span>
              </div>
              <div className="archive-controls">
                <label className="archive-check">
                  <input type="checkbox" checked={onlyDifferent} onChange={(e) => setOnlyDifferent(e.target.checked)} />
                  Solo carpetas con diferencias
                </label>
                <span className="archive-muted">Orden:</span>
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
                  Desplegar todo
                </button>
                <button type="button" className="archive-chip" onClick={() => setExpanded(new Set(['']))}>Plegar</button>
              </div>
            </div>

            <div className="archive-table" role="treegrid" aria-label={`Carpetas de ${result.a} comparadas con ${result.b}`}>
              <div className="archive-row compare-row archive-head" role="row">
                <span role="columnheader">Carpeta de {result.a}</span>
                <span role="columnheader" className="num">Archivos</span>
                <span role="columnheader" className="num">Tamaño</span>
                <span role="columnheader">¿En {result.b}?</span>
                <span role="columnheader" className="num">Solo aquí</span>
                <span role="columnheader" className="num">Problemas</span>
                <span role="columnheader">Su contenido en {result.b} está en</span>
                <span role="columnheader" />
              </div>
              {rows.map(({ node, depth }) => {
                const missingWhole = node.files > 0 && node.both === 0 && node.only > 0;
                // Its own files (not those of its subfolders) are all missing on B, while its subfolders are there
                const ownMissing = !missingWhole && node.children.length > 0 && node.own_only > 0
                  && node.own_only === node.own_files;
                const onlyTitle = node.only && node.children.length
                  ? `${node.own_only.toLocaleString()} (${size(node.own_only_bytes)}) en esta misma carpeta, `
                    + `${(node.only - node.own_only).toLocaleString()} (${size(node.only_bytes - node.own_only_bytes)}) `
                    + 'en sus subcarpetas'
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
                            aria-label={expanded.has(node.path) ? 'Plegar' : 'Desplegar'}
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
                            title={`En ${result.b} esta carpeta se llama «${partnerName}». Haz clic para darles a las dos el mismo nombre.`}
                            onClick={() => setRenaming(node)}
                          >
                            nombre distinto
                          </button>
                        )}
                        {node.gone > 0 && (
                          <span className="archive-problem" title={`${node.gone} archivos han desaparecido desde el último escaneo`}>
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
                        title={problems(node) ? `${node.empty} vacíos, ${node.damaged} no se abren, ${node.unreadable} ilegibles`
                          + ` · ${node.recoverable} con un archivo bueno del mismo nombre en ${result.b}` : undefined}
                      >
                        {problems(node) ? (
                          <>
                            {problems(node).toLocaleString()}
                            <div className="compare-only-size">
                              {/* Empty files have no size: say what they are instead of "0 B" */}
                              {node.problem_bytes > 0 && size(node.problem_bytes)}
                              {node.problem_bytes > 0 && node.empty > 0 && ' · '}
                              {node.empty > 0 && (node.empty === problems(node) ? 'vacíos' : `${node.empty.toLocaleString()} vacíos`)}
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
                            title={`Sus ${node.own_files.toLocaleString()} archivos propios (${size(node.own_only_bytes)}) no están `
                              + `en ${result.b}; lo que sigue es dónde están sus subcarpetas`}
                          >
                            <FileWarning size={14} /> {node.own_files === 1 ? 'falta 1 archivo propio' : `faltan ${node.own_files.toLocaleString()} archivos propios`} ·
                          </span>
                        )}
                        {missingWhole ? (
                          <span className="compare-missing"><FileWarning size={14} /> no está en {result.b}</span>
                        ) : node.partner !== null ? (
                          <>
                            {node.partner === node.path
                              ? <span className="archive-muted">misma ruta</span>
                              : node.partner || '(raíz)'}
                            {node.partner_files < node.both && (
                              <span
                                className="archive-muted"
                                title={`${node.both - node.partner_files} de sus archivos están en otro sitio de ${result.b}`}
                              >
                                {' '}· {Math.floor((100 * node.partner_files) / node.both)}%
                              </span>
                            )}
                          </>
                        ) : node.partner_scattered ? (
                          <span className="archive-muted">repartida en varias carpetas</span>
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
                            title={`Copiar a ${result.b} (o a otros discos) lo que les falta de esta carpeta: unos `
                              + `${size(node.only_bytes)} (la cifra exacta sale en el paso siguiente)`
                              + (kind ? `. Solo ${KINDS[kind].toLowerCase()}, como en el filtro` : '')}
                          >
                            <CopyIcon size={14} />
                            Copiar · {size(node.only_bytes)}
                          </button>
                        )}
                        {problems(node) > 0 && (
                          <button
                            type="button"
                            className="archive-chip"
                            onClick={() => setRepairing(node)}
                            title={`Sustituir sus ${problems(node)} archivos vacíos o dañados por la copia buena de `
                              + `${result.b}, o limpiarlos`
                              + (kind ? `. Solo ${KINDS[kind].toLowerCase()}, como en el filtro` : '')}
                          >
                            <Wrench size={14} />
                            Reparar · {problems(node).toLocaleString()}
                          </button>
                        )}
                        {node.reviewed && node.partner_reviewed ? (
                          <span className="compare-validated" title={`Revisada en ${result.a} y en ${result.b}`}>
                            <CheckCircle2 size={14} /> validada
                          </span>
                        ) : differences(node) === 0 && node.files > 0 && node.partner !== null
                          && node.partner_files === node.both && (
                          <button
                            type="button"
                            className="archive-chip"
                            disabled={validating !== null}
                            onClick={() => validate(node)}
                            title={`El mismo contenido en los dos: marcar como revisadas esta carpeta y «${node.partner || '(raíz)'}» en ${result.b}`}
                          >
                            <CheckCheck size={14} />
                            Validar
                          </button>
                        )}
                        {kind === 'video' && node.files > 0 && connected[result.a] && (
                          <button
                            type="button"
                            className="archive-chip"
                            onClick={() => navigate(`/archive/videos?${new URLSearchParams({ volume: result.a, path: node.path })}`)}
                            title="Buscar los vídeos pesados de esta carpeta y hacerlos más pequeños, eligiéndolos uno a uno"
                          >
                            <Film size={14} />
                            Reducir
                          </button>
                        )}
                        {node.files > 0 && (
                          <button
                            type="button"
                            className={`archive-chip${openFiles?.path === node.path ? ' active' : ''}`}
                            onClick={() => showFiles(node.path)}
                            title="Los archivos de esta carpeta y sus subcarpetas que no están bien en el otro disco"
                          >
                            <List size={14} />
                            Archivos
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
