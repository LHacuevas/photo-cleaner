import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle, ArrowLeft, ArrowLeftRight, BookImage, CheckCheck, CheckCircle2, ChevronDown, ChevronRight, CircleDashed,
  Copy, Eraser, Film, HardDrive, LifeBuoy, RefreshCw, Square, CheckSquare, Star,
} from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import { useToast } from '../components/Toast';
import CatalogCommands from '../components/CatalogCommands';
import CatalogSyncDialog from '../components/CatalogSyncDialog';
import OpenInExplorer from '../components/OpenInExplorer';
import { formatFileSize } from '../utils/format';
import './Archive.css';

const CONNECTED_POLL_MS = 15000;

const SORTS = {
  size: { label: 'Espacio', compare: (a, b) => b.bytes - a.bytes },
  name: { label: 'Nombre', compare: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }) },
  average: { label: 'Media / foto', compare: (a, b) => averagePhoto(a) - averagePhoto(b) },
};

function size(bytes) {
  return bytes ? formatFileSize(bytes) : '—';
}

function averagePhoto(node) {
  return node.photos ? node.photo_bytes / node.photos : Infinity;
}

function utcDate(value) {
  return value ? new Date(`${value}Z`).toLocaleString('es-ES') : 'nunca';
}

// copies[n] = photos and videos readable on n backup disks
function copySlot(n, disks) {
  if (n === disks) {
    return { label: disks === 2 ? 'en los dos discos' : `en los ${disks} discos`, tone: 'good' };
  }
  if (n === 0) {
    return { label: 'en ningún disco de backup', tone: 'none' };
  }
  if (n === 1) {
    return { label: 'en 1 solo disco', tone: 'critical' };
  }
  return { label: `en ${n} de ${disks} discos`, tone: 'warning' };
}

function copiesTitle(copies, disks) {
  const total = copies.reduce((a, b) => a + b, 0);
  if (!total) {
    return 'Sin fotos ni vídeos';
  }
  return copies
    .map((count, n) => ({ count, n }))
    .filter(({ count }) => count)
    .reverse()
    .map(({ count, n }) => `${count.toLocaleString()} ${copySlot(n, disks).label} (${Math.round((100 * count) / total)}%)`)
    .join('\n');
}

function CopiesBar({ copies, disks, large = false }) {
  const total = copies.reduce((a, b) => a + b, 0);
  if (!total) {
    return <span className="archive-muted">—</span>;
  }
  return (
    <div className={`copies-bar${large ? ' large' : ''}`} title={copiesTitle(copies, disks)}>
      {copies
        .map((count, n) => ({ count, n }))
        .reverse()
        .filter(({ count }) => count)
        .map(({ count, n }) => (
          <span
            key={n}
            className={`copies-segment tone-${copySlot(n, disks).tone}`}
            style={{ flexGrow: count }}
          />
        ))}
    </div>
  );
}

function ReviewControl({ node, busy, onReview }) {
  if (node.review === 'none') {
    // Nothing of its own to check: its state is that of its subfolders
    return node.reviewed ? (
      <CheckCircle2 size={18} className="review-icon reviewed" aria-label="Revisada (con todas sus subcarpetas)" />
    ) : (
      <CircleDashed size={18} className="review-icon pending" aria-label="Quedan subcarpetas por revisar" />
    );
  }
  const titles = {
    pending: 'Marcar como revisados los archivos propios de esta carpeta',
    ok: `Revisada el ${utcDate(node.reviewed_at)}. Haz clic para quitar la marca.`,
    changed: `Ha cambiado desde que se revisó el ${utcDate(node.reviewed_at)}: se han añadido, quitado o `
      + 'sustituido archivos. Haz clic para darla otra vez por revisada.',
  };
  const Icon = node.review === 'ok' ? CheckSquare : node.review === 'changed' ? AlertTriangle : Square;
  return (
    <button
      type="button"
      className={`review-toggle review-${node.review}`}
      title={titles[node.review]}
      aria-label={titles[node.review]}
      aria-pressed={node.review === 'ok'}
      disabled={busy}
      onClick={(e) => {
        e.stopPropagation();
        onReview(node, node.review !== 'ok', false);
      }}
    >
      <Icon size={18} />
    </button>
  );
}

function media(node) {
  return node.photos + node.videos;
}

function favoritesPending(node) {
  return node.fav_reviewed < media(node);
}

// Favorites of the folder and how much of it has been looked at in search of them (on any disk)
function FavoritesCell({ node, onOpen }) {
  const total = media(node);
  if (!total) {
    return <span className="archive-muted">—</span>;
  }
  const share = Math.min(1, node.fav_reviewed / total);
  return (
    <button
      type="button"
      className="archive-favorites"
      onClick={onOpen}
      title={`${node.favorites.toLocaleString()} favoritas · ${node.fav_reviewed.toLocaleString()} de `
        + `${total.toLocaleString()} fotos y vídeos mirados en busca de favoritas. Haz clic para ver las fotos.`}
    >
      <Star size={13} className="favorite-inline" fill={node.favorites ? 'currentColor' : 'none'} />
      <span className="num">{node.favorites.toLocaleString()}</span>
      {share >= 1 ? (
        <CheckCircle2 size={14} className="reviewed-label" aria-label="mirada" />
      ) : (
        <span className="fav-track"><span className="fav-fill" style={{ width: `${share * 100}%` }} /></span>
      )}
    </button>
  );
}

function SummaryTile({ label, value, detail, children }) {
  return (
    <div className="archive-tile">
      <div className="archive-tile-label">{label}</div>
      <div className="archive-tile-value">{value}</div>
      {detail && <div className="archive-tile-detail">{detail}</div>}
      {children}
    </div>
  );
}

function Archive() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const [volumes, setVolumes] = useState([]);
  const [tree, setTree] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busyPath, setBusyPath] = useState(null);
  const [expanded, setExpanded] = useState(() => new Set(['']));
  const [sort, setSort] = useState('size');
  const [onlyPending, setOnlyPending] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [onlyFavoritesPending, setOnlyFavoritesPending] = useState(false);

  const selected = searchParams.get('disk') || volumes[0]?.name || null;

  const loadVolumes = useCallback((refresh = false, quiet = false) => (
    catalogAPI.volumes(refresh)
      .then((response) => setVolumes(response.data))
      .catch((error) => !quiet && toast.error(apiErrorMessage(error, 'No se pueden cargar los discos catalogados')))
  ), [toast]);

  useEffect(() => {
    loadVolumes().finally(() => setLoading(false));
    // Plugging or unplugging a disk shows up by itself
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') {
        loadVolumes(true, true);
      }
    }, CONNECTED_POLL_MS);
    return () => clearInterval(timer);
  }, [loadVolumes]);

  const loadTree = useCallback(async (volume) => {
    try {
      const response = await catalogAPI.folders(volume);
      setTree(response.data);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se pueden cargar las carpetas de este disco'));
    }
  }, [toast]);

  useEffect(() => {
    if (!selected) {
      return;
    }
    setTree(null);
    setExpanded(new Set(['']));
    loadTree(selected);
  }, [selected, loadTree]);

  const nodes = useMemo(() => {
    const byPath = new Map();
    for (const folder of tree?.folders || []) {
      byPath.set(folder.path, folder);
    }
    return byPath;
  }, [tree]);

  const disks = tree?.backups.length || 0;
  const root = nodes.get('');

  // On opening a disk, go down while a folder holds just one subfolder ("Fotos"): that level says nothing
  const openedVolume = tree?.volume;
  useEffect(() => {
    if (!openedVolume) {
      return;
    }
    const open = new Set(['']);
    let node = nodes.get('');
    while (node && node.children.length === 1 && node.own_files === 0) {
      node = nodes.get(node.children[0]);
      open.add(node.path);
    }
    setExpanded(open);
    // Only when another disk is opened, not when the tree reloads after a review
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openedVolume]);

  const rows = useMemo(() => {
    const result = [];
    const visit = (node, depth) => {
      result.push({ node, depth });
      if (!expanded.has(node.path)) {
        return;
      }
      node.children
        .map((path) => nodes.get(path))
        .filter((child) => (!onlyPending || !child.reviewed) && (!onlyFavoritesPending || favoritesPending(child)))
        .sort(SORTS[sort].compare)
        .forEach((child) => visit(child, depth + 1));
    };
    if (root) {
      visit(root, 0);
    }
    return result;
  }, [nodes, root, expanded, sort, onlyPending, onlyFavoritesPending]);

  // A folder with photos of its own opens alone; one that only holds subfolders, with them
  const openFolder = (node) => {
    const params = new URLSearchParams({ volume: tree.volume, path: node.path });
    if (!node.own_media) {
      params.set('sub', '1');
    }
    navigate(`/archive/review?${params.toString()}`);
  };

  const lookForFavorites = async () => {
    try {
      const next = (await catalogAPI.nextPendingFolder(selected)).data.path;
      if (next === null) {
        toast.success(`Ya has mirado todas las carpetas de ${selected} en busca de favoritas`);
        return;
      }
      navigate(`/archive/review?${new URLSearchParams({ volume: selected, path: next }).toString()}`);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se encuentra la carpeta siguiente'));
    }
  };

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

  const expandAll = () => setExpanded(new Set(tree.folders.filter((f) => f.children.length).map((f) => f.path)));

  const review = async (node, reviewed, recursive) => {
    if (!reviewed && recursive && node.folders_reviewed > 1
      && !window.confirm(`¿Quitar la marca de revisada a las ${node.folders_reviewed} carpetas que hay dentro de «${node.name}»?`)) {
      return;
    }
    const pending = node.folders_to_review - node.folders_reviewed;
    if (reviewed && recursive && pending > 1
      && !window.confirm(`¿Marcar como revisadas las ${pending} carpetas sin revisar que hay dentro de «${node.name}»?`)) {
      return;
    }
    setBusyPath(node.path);
    try {
      await catalogAPI.review(tree.volume, node.path, reviewed, recursive);
      await loadTree(tree.volume);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se puede guardar la revisión'));
    } finally {
      setBusyPath(null);
    }
  };

  const selectDisk = (name) => setSearchParams({ disk: name });

  return (
    <div className="archive-page">
      <div className="header">
        <div className="archive-title">
          <button type="button" className="btn btn-secondary archive-back" onClick={() => navigate('/')}>
            <ArrowLeft size={18} />
          </button>
          <h1>Catálogo del archivo</h1>
        </div>
        <div className="archive-title">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(`/archive/compare${selected ? `?a=${encodeURIComponent(selected)}` : ''}`)}
            disabled={volumes.length < 2}
            title="Lo que tiene un disco y le falta al otro, carpeta a carpeta"
          >
            <ArrowLeftRight size={18} />
            Comparar discos
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setSyncing(true)}
            disabled={volumes.length < 2}
            title="Dar a cada disco de backup lo que le falta de los demás"
          >
            <Copy size={18} />
            Sincronizar discos
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={lookForFavorites}
            disabled={!selected}
            title="Abrir la siguiente carpeta de este disco con fotos que aún no has mirado en busca de favoritas"
          >
            <Star size={18} />
            Buscar favoritas
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(`/archive/videos${selected ? `?volume=${encodeURIComponent(selected)}` : ''}`)}
            title="Hacer más pequeños los vídeos pesados (H.265), eligiendo vídeo a vídeo, y ponerlos en todos los discos"
          >
            <Film size={18} />
            Reducir vídeos
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate('/archive/favorites')}
            title="Buscar favoritas por fecha, lugar, cámara o carpeta, y copiarlas a una carpeta del PC para un álbum"
          >
            <BookImage size={18} />
            Álbum
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(`/archive/cleanup${selected ? `?volume=${encodeURIComponent(selected)}` : ''}`)}
            title="Copias idénticas dentro de un disco, y vaciar la papelera de cada disco"
          >
            <Eraser size={18} />
            Liberar espacio
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(`/archive/rescue${selected ? `?volume=${encodeURIComponent(selected)}` : ''}`)}
            title="Salvar lo que queda de las fotos dañadas que no tienen una copia buena"
          >
            <LifeBuoy size={18} />
            Rescatar
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              loadVolumes(true);
              if (selected) {
                loadTree(selected);
              }
            }}
            disabled={!selected}
            title="Recargar: después de escanear un disco con catalog.py, o para comprobar qué discos están conectados"
          >
            <RefreshCw size={18} />
            Recargar
          </button>
        </div>
      </div>

      <div className="archive-content">
        {loading && <div className="gallery-loading"><div className="spinner"></div></div>}

        {!loading && volumes.length === 0 && (
          <div className="card archive-empty">
            <HardDrive size={48} opacity={0.4} />
            <h3>Todavía no hay discos catalogados</h3>
            <p>Cataloga un disco desde la carpeta backend: <code>python catalog.py escanear E:\ --nombre &quot;WD 4TB&quot;</code></p>
          </div>
        )}

        {volumes.length > 0 && (
          <div className="archive-disks" role="tablist">
            {volumes.map((volume) => (
              <button
                key={volume.name}
                type="button"
                role="tab"
                aria-selected={volume.name === selected}
                className={`archive-disk${volume.name === selected ? ' active' : ''}`}
                onClick={() => selectDisk(volume.name)}
              >
                <HardDrive size={18} />
                <span className="archive-disk-name">{volume.name}</span>
                <span className="archive-disk-meta">
                  {size(volume.bytes)} · {volume.files.toLocaleString()} archivos · {volume.role}
                </span>
                <span
                  className={`archive-disk-status${volume.connected ? ' online' : ''}`}
                  title={volume.connected
                    ? 'Conectado ahora: se pueden abrir sus fotos a tamaño completo'
                    : 'Sin conectar: las miniaturas y el catálogo siguen funcionando'}
                >
                  <span className="status-dot" aria-hidden="true" />
                  {volume.connected ? `Conectado · ${volume.root}` : 'Sin conectar'}
                </span>
              </button>
            ))}
          </div>
        )}

        {selected && !tree && !loading && <div className="gallery-loading"><div className="spinner"></div></div>}

        {root && (
          <>
            <div className="archive-summary">
              <SummaryTile
                label="Espacio"
                value={size(root.bytes)}
                detail={`${root.files.toLocaleString()} archivos · escaneado: ${utcDate(tree.last_scanned)}`}
              />
              <SummaryTile
                label="Fotos"
                value={root.photos.toLocaleString()}
                detail={`${size(root.photo_bytes)} · ${root.videos.toLocaleString()} vídeos (${size(root.video_bytes)})`}
              />
              <SummaryTile
                label="Media por foto"
                value={root.photos ? size(root.photo_bytes / root.photos) : '—'}
                detail="todo el disco"
              />
              <SummaryTile
                label="Revisado"
                value={`${root.folders_reviewed} / ${root.folders_to_review} carpetas`}
                detail={`${root.bytes ? Math.round((100 * root.reviewed_bytes) / root.bytes) : 0}% del espacio`
                  + (root.reviewed ? ' · todo hecho' : '')}
              >
                <div className="review-progress">
                  <span style={{ width: `${root.bytes ? (100 * root.reviewed_bytes) / root.bytes : 0}%` }} />
                </div>
              </SummaryTile>
              <SummaryTile
                label={`Copias en ${disks === 1 ? 'el disco' : `los ${disks} discos`} de backup`}
                value={root.copies[disks] && root.copies.reduce((a, b) => a + b, 0)
                  ? `${Math.round((100 * root.copies[disks]) / root.copies.reduce((a, b) => a + b, 0))}% en todos`
                  : '—'}
                detail={tree.backups.join(', ')}
              >
                <CopiesBar copies={root.copies} disks={disks} large />
              </SummaryTile>
              <SummaryTile
                label="Favoritas"
                value={root.favorites.toLocaleString()}
                detail={media(root)
                  ? `${Math.round((100 * root.fav_reviewed) / media(root))}% de las fotos y vídeos mirados`
                  : 'sin fotos'}
              >
                <div className="review-progress">
                  <span style={{ width: `${media(root) ? (100 * root.fav_reviewed) / media(root) : 0}%` }} />
                </div>
              </SummaryTile>
            </div>

            {(root.problems > 0 || root.gone > 0) && (
              <div className="archive-warning">
                <AlertTriangle size={18} />
                <span>
                  {root.problems > 0 && `${root.problems.toLocaleString()} archivos están ilegibles, vacíos o dañados. `}
                  {root.gone > 0 && `${root.gone.toLocaleString()} archivos catalogados ya no están en el disco. `}
                  La lista está en <code>python catalog.py cobertura</code>.
                </span>
              </div>
            )}

            <div className="archive-toolbar">
              <div className="archive-legend" aria-label="Leyenda de las copias">
                {Array.from({ length: disks + 1 }, (_, n) => disks - n)
                  .filter((n) => n > 0 || root.copies[0] > 0)
                  .map((n) => {
                    const slot = copySlot(n, disks);
                    return (
                      <span key={n} className="legend-item">
                        <span className={`legend-swatch tone-${slot.tone}`} />
                        {slot.label}
                      </span>
                    );
                  })}
              </div>
              <div className="archive-controls">
                <label className="archive-check">
                  <input type="checkbox" checked={onlyPending} onChange={(e) => setOnlyPending(e.target.checked)} />
                  Solo sin revisar
                </label>
                <label className="archive-check" title="Solo las carpetas con fotos que aún no has mirado en busca de favoritas">
                  <input
                    type="checkbox"
                    checked={onlyFavoritesPending}
                    onChange={(e) => setOnlyFavoritesPending(e.target.checked)}
                  />
                  Favoritas pendientes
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
                <button type="button" className="archive-chip" onClick={expandAll}>Desplegar todo</button>
                <button type="button" className="archive-chip" onClick={() => setExpanded(new Set(['']))}>
                  Plegar
                </button>
              </div>
            </div>

            <div className="archive-table" role="treegrid" aria-label={`Carpetas de ${tree.volume}`}>
              <div className="archive-row archive-head" role="row">
                <span role="columnheader">Carpeta</span>
                <span role="columnheader">Espacio (parte de la carpeta madre)</span>
                <span role="columnheader" className="num">Fotos</span>
                <span role="columnheader" className="num">Media / foto</span>
                <span role="columnheader">Copias</span>
                <span role="columnheader">Revisado</span>
                <span role="columnheader" title="Favoritas, y cuánto has mirado ya buscándolas">Favoritas</span>
                <span role="columnheader" />
              </div>
              {rows.map(({ node, depth }) => {
                const parent = node.parent !== null ? nodes.get(node.parent) : null;
                const share = parent?.bytes ? node.bytes / parent.bytes : 1;
                const busy = busyPath !== null;
                return (
                  <div
                    key={node.path}
                    role="row"
                    aria-level={depth + 1}
                    aria-expanded={node.children.length ? expanded.has(node.path) : undefined}
                    className={`archive-row${node.reviewed ? ' is-reviewed' : ''}`}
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
                      <ReviewControl node={node} busy={busy} onReview={review} />
                      <span className="archive-folder" title={node.path || node.name}>{node.name}</span>
                      {(node.problems > 0 || node.gone > 0) && (
                        <span
                          className="archive-problem"
                          title={`${node.problems} ilegibles, vacíos o dañados · ${node.gone} ya no están en el disco`}
                        >
                          <AlertTriangle size={14} aria-label={`${node.problems} con problemas, ${node.gone} desaparecidos`} />
                        </span>
                      )}
                    </span>
                    <span
                      className="archive-space"
                      title={`${size(node.bytes)} · ${Math.round(share * 100)}% de ${parent ? parent.name : 'todo el disco'}`
                        + (node.own_files ? `\nSus propios archivos: ${node.own_files} (${size(node.own_bytes)})` : '')}
                    >
                      <span className="space-track">
                        <span className="space-fill" style={{ width: `${Math.max(share * 100, node.bytes ? 0.5 : 0)}%` }} />
                      </span>
                      <span className="space-value">{size(node.bytes)}</span>
                    </span>
                    <span className="num" title={`${node.videos} vídeos (${size(node.video_bytes)})`}>
                      {node.photos.toLocaleString()}
                    </span>
                    <span className="num">{node.photos ? size(node.photo_bytes / node.photos) : '—'}</span>
                    <span><CopiesBar copies={node.copies} disks={disks} /></span>
                    <span className="archive-reviewed">
                      {node.folders_to_review === 0 ? (
                        <span className="archive-muted">—</span>
                      ) : node.reviewed ? (
                        <span className="reviewed-label">
                          <CheckCircle2 size={14} /> hecho
                        </span>
                      ) : (
                        <span title={`${Math.round((100 * node.reviewed_bytes) / (node.bytes || 1))}% del espacio`}>
                          {node.folders_reviewed}/{node.folders_to_review}
                          {node.review === 'changed' && <span className="changed-label"> · ha cambiado</span>}
                        </span>
                      )}
                    </span>
                    <span><FavoritesCell node={node} onOpen={() => openFolder(node)} /></span>
                    <span className="archive-actions">
                      <OpenInExplorer
                        volume={tree.volume}
                        path={node.path}
                        connected={volumes.find((v) => v.name === tree.volume)?.connected}
                      />
                      {node.children.length > 0 && (
                        <button
                          type="button"
                          className="archive-chip"
                          disabled={busy}
                          onClick={() => review(node, !node.reviewed, true)}
                          title={node.reviewed
                            ? 'Quitar la marca de revisada a esta carpeta y a todo lo que hay dentro'
                            : 'Marcar como revisada esta carpeta y todo lo que hay dentro'}
                        >
                          <CheckCheck size={14} />
                          {node.reviewed ? 'Desmarcar todo' : 'Marcar todo'}
                        </button>
                      )}
                    </span>
                  </div>
                );
              })}
            </div>
          </>
        )}

        {volumes.length > 0 && (
          <div className="archive-commands">
            <CatalogCommands volumes={volumes} showVolumes={false} />
          </div>
        )}
      </div>

      {syncing && (
        <CatalogSyncDialog
          volumes={volumes}
          onClose={() => setSyncing(false)}
          onDone={() => {
            loadVolumes(true);
            if (selected) {
              loadTree(selected);
            }
          }}
        />
      )}
    </div>
  );
}

export default Archive;
