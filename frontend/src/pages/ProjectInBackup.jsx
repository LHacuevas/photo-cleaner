import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft, Check, ChevronLeft, ChevronRight, Film, FileText, HardDriveUpload, Image, ImageOff, RotateCcw, Star, Trash2, X,
} from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages, foldersAPI, photosAPI } from '../services/api';
import { useToast } from '../components/Toast';
import { Side } from '../components/CatalogPhotoCompare';
import ProjectBackupDialog from '../components/ProjectBackupDialog';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { size } from '../utils/videos';
import './Archive.css';
import './ArchiveCompare.css';
import '../components/CatalogDialogs.css';
import '../components/CatalogPhotoCompare.css';
import './ArchiveVideos.css';
import './ProjectInBackup.css';

const FINISHED = ['completed', 'failed', 'cancelled'];
const files = (count) => `${count.toLocaleString()} ${count === 1 ? 'archivo' : 'archivos'}`;
const KINDS = [['', 'Todo'], ['photo', 'Fotos'], ['video', 'Vídeos'], ['other', 'Otros']];
const folderOf = (path) => path.split('/').slice(0, -1).join('/');
const nameOf = (path) => path.split('/').pop();
const totalSize = (items) => items.reduce((sum, item) => sum + item.total_size, 0);
const onDisks = (item) => [...new Set(item.copies.map((c) => c.disk))].join(', ');

// On a single disk, or on none of the connected ones, the project's file may be the only other copy
const isOnlyCopy = (item) => item.disks < 2;
const isUnchecked = (item) => !item.copies.some((c) => c.connected);

const LEFT_OUT = {
  live: (n) => `${n.toLocaleString()} Live Photos que en los discos están a medias: solo la foto, o solo su vídeo. `
    + 'Envía antes el proyecto a los backups y aparecerán aquí.',
  edits: (n) => `${n.toLocaleString()} archivos .AAE (ediciones del iPhone) cuya foto se queda en el proyecto.`,
  discarded: (n) => `${files(n)} que en el archivo están descartados: su copia va a ir a la papelera de los discos.`,
};

function Card({ item, marked, onToggle, onOpen }) {
  const [noThumb, setNoThumb] = useState(false);
  const Icon = item.kind === 'video' ? Film : item.kind === 'other' ? FileText : ImageOff;
  return (
    <div className={`compare-card in-backup-card ${marked ? 'is-marked' : ''}`}>
      <button type="button" className="in-backup-open" onClick={onOpen} title={`Comparar ${item.path} con su copia`}>
        <span className="compare-thumb">
          {item.kind !== 'other' && !noThumb ? (
            <img
              src={item.has_thumb ? photosAPI.getFile(item.photo_id, true, false, item.version) : catalogImages.thumb(item.sha256)}
              alt={item.path}
              loading="lazy"
              onError={() => setNoThumb(true)}
            />
          ) : <Icon size={28} />}
          {(item.kind === 'video' || item.live) && (
            <span className="compare-video-badge" title={item.live ? 'Live Photo' : 'Vídeo'}><Film size={12} /></span>
          )}
        </span>
        <span className="compare-card-name">
          {item.favorite && <Star size={11} fill="currentColor" />} {nameOf(item.path)}
        </span>
        <span className="compare-card-size">{size(item.total_size)} · {onDisks(item)}</span>
        {isOnlyCopy(item) && <span className="in-backup-tag">Solo en un disco</span>}
        {item.copies[0].reduced && <span className="in-backup-tag">Allí está reducida</span>}
      </button>
      <label className="in-backup-check" title="Marcar para quitarla del proyecto">
        <input type="checkbox" checked={marked} onChange={onToggle} aria-label={`Quitar ${item.path} del proyecto`} />
      </label>
    </div>
  );
}

// The project's file. Mounted again (key) for every one, so a failure is not carried over
function ProjectSide({ folderId, item }) {
  const [failed, setFailed] = useState(false);
  return (
    <div className="photo-side">
      <div className="photo-side-title">En el proyecto (PC)</div>
      <div className="photo-frame">
        {failed || item.kind === 'other' ? (
          <span className="archive-muted">
            <FileText size={40} /><br />
            {failed ? 'El navegador no puede mostrar este archivo' : 'Este tipo de archivo no se puede ver aquí'}
          </span>
        ) : item.photo_id === null ? (
          <video
            src={catalogImages.projectFile(folderId, item.path)}
            poster={catalogImages.thumb(item.sha256)}
            controls
            preload="metadata"
            onError={() => setFailed(true)}
          />
        ) : (
          <img src={photosAPI.getFile(item.photo_id, false, false, item.version)} alt={item.path} onError={() => setFailed(true)} />
        )}
      </div>
      <div className="photo-side-meta">
        <div className="photo-path-row"><div className="photo-path" title={item.path}>{item.path}</div></div>
        <div className="archive-muted">
          {size(item.size)}
          {item.live && ' · Live Photo: su vídeo va con ella, y también está en el backup'}
          {item.edits && ` · con sus ediciones (${nameOf(item.edits)})`}
        </div>
      </div>
    </div>
  );
}

function Viewer({ folderId, items, index, marked, onIndex, onDecide, onClose }) {
  const item = items[index];
  const [copyIndex, setCopyIndex] = useState(0);
  const copy = item.copies[copyIndex] || item.copies[0];

  // Deciding goes on to the next one; on the last, it stays
  const decide = useCallback((remove) => {
    onDecide(item, remove);
    if (index < items.length - 1) {
      onIndex(index + 1);
    }
  }, [item, index, items.length, onDecide, onIndex]);

  useEffect(() => {
    const onKey = (e) => {
      if (e.ctrlKey || e.altKey || e.metaKey || e.target.tagName === 'VIDEO') {
        return;
      }
      const action = {
        Escape: onClose,
        ArrowLeft: () => index > 0 && onIndex(index - 1),
        ArrowRight: () => index < items.length - 1 && onIndex(index + 1),
        Delete: () => decide(true),
        x: () => decide(true),
        c: () => decide(false),
      }[e.key.length === 1 ? e.key.toLowerCase() : e.key];
      if (action) {
        e.preventDefault();
        action();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [index, items.length, onIndex, onClose, decide]);

  return (
    <div className="photo-compare-backdrop" onClick={onClose} role="dialog" aria-modal="true" aria-label="Comparar con el backup">
      <div className="photo-compare" onClick={(e) => e.stopPropagation()}>
        <div className="photo-compare-head">
          <div>
            {copy.reduced ? (
              <strong className="dialog-warn-text">
                En el backup está la versión reducida ({size(copy.size)}); la del proyecto es la original ({size(item.size)})
              </strong>
            ) : <strong><Check size={14} /> Es el mismo archivo: contenido idéntico, byte a byte</strong>}
            <div className="archive-muted photo-note">
              {isOnlyCopy(item) ? <span className="dialog-warn-text">Solo en un disco de backup: {onDisks(item)}</span>
                : `En ${item.disks} discos de backup: ${onDisks(item)}`}
              {isUnchecked(item) && <span className="dialog-warn-text"> · sin conectar, según su último escaneo</span>}
            </div>
          </div>
          <div className="photo-compare-nav">
            <span className="archive-muted">{(index + 1).toLocaleString()} / {items.length.toLocaleString()}</span>
            <button type="button" className="archive-chip" disabled={index === 0} onClick={() => onIndex(index - 1)} aria-label="Anterior">
              <ChevronLeft size={16} />
            </button>
            <button
              type="button"
              className="archive-chip"
              disabled={index === items.length - 1}
              onClick={() => onIndex(index + 1)}
              aria-label="Siguiente"
            >
              <ChevronRight size={16} />
            </button>
            <button type="button" className="archive-chip" onClick={onClose} aria-label="Cerrar"><X size={16} /></button>
          </div>
        </div>
        <div className="photo-compare-sides">
          <ProjectSide folderId={folderId} item={item} />
          <Side
            key={`${copy.disk}:${copy.path}`}
            title={`En el backup: ${copy.disk}`}
            volume={copy.disk}
            connected={copy.connected}
            path={copy.path}
            sha256={copy.sha256}
            size={copy.size}
          />
        </div>
        <div className="in-backup-foot">
          <span className="in-backup-copies">
            {item.copies.length > 1 && item.copies.map((c, i) => (
              <button
                key={`${c.disk}:${c.path}`}
                type="button"
                className={`archive-chip ${c === copy ? 'active' : ''}`}
                title={c.path}
                onClick={() => setCopyIndex(i)}
              >
                {c.disk}{!c.connected && ' (sin conectar)'}
              </button>
            ))}
          </span>
          <button type="button" className="btn btn-secondary" onClick={() => decide(false)}>
            {!marked && <Check size={16} />} Conservar en el proyecto (C)
          </button>
          <button type="button" className={`btn ${marked ? 'btn-primary' : 'btn-secondary'}`} onClick={() => decide(true)}>
            <Trash2 size={16} /> {marked ? 'Marcada para quitar' : 'Quitar del proyecto'} (X)
          </button>
        </div>
      </div>
    </div>
  );
}

// The files of a project the backup disks already have, to compare each with its copy and take out of the project
// the ones not needed. They go to cancellate/, and the disks keep theirs.
function ProjectInBackup() {
  const { folderId: folderParam } = useParams();
  const folderId = Number(folderParam);
  const navigate = useNavigate();
  const toast = useToast();
  const search = useBackgroundTask();
  const change = useBackgroundTask();
  const { setTaskId: setSearchId } = search;
  const [name, setName] = useState('');
  const [data, setData] = useState(null);
  const [marked, setMarked] = useState(() => new Set());
  const [kind, setKind] = useState('');
  const [onlyMarked, setOnlyMarked] = useState(false);
  const [viewing, setViewing] = useState(null);     // path of the one shown large
  const [error, setError] = useState(null);
  const [sending, setSending] = useState(false);
  const [changing, setChanging] = useState(null);   // 'remove' | 'restore': what the last change was

  const look = useCallback(async () => {
    setError(null);
    try {
      setSearchId((await catalogAPI.projectInBackup(folderId)).data.task_id);
    } catch (err) {
      setError(apiErrorMessage(err, 'No se puede comparar el proyecto con los discos'));
    }
  }, [folderId, setSearchId]);

  useEffect(() => {
    look();
    foldersAPI.list()
      .then((response) => setName(response.data.find((f) => f.id === folderId)?.name || ''))
      .catch(() => {});   // only the title
  }, [look, folderId]);

  useEffect(() => {
    if (search.status === 'completed' && search.result?.items) {
      const paths = new Set(search.result.items.map((item) => item.path));
      setData(search.result);
      setMarked((current) => new Set([...current].filter((path) => paths.has(path))));
    }
  }, [search.status, search.result]);

  // Look again after a change, also after stopping it halfway
  useEffect(() => {
    if (FINISHED.includes(change.status)) {
      setViewing(null);
      look();
    }
  }, [change.status, look]);

  const items = useMemo(() => data?.items || [], [data]);
  const counts = useMemo(() => Object.fromEntries(KINDS.map(([key]) => (
    [key, key ? items.filter((item) => item.kind === key).length : items.length]))), [items]);
  // Together with those in the same folder of the backup: usually the same import
  const groups = useMemo(() => {
    const shown = items.filter((item) => (!kind || item.kind === kind) && (!onlyMarked || marked.has(item.path)));
    const byFolder = new Map();
    shown.forEach((item) => {
      const folder = folderOf(item.copies[0].path);
      if (!byFolder.has(folder)) {
        byFolder.set(folder, []);
      }
      byFolder.get(folder).push(item);
    });
    return [...byFolder.entries()].sort((a, b) => b[1].length - a[1].length);
  }, [items, kind, onlyMarked, marked]);
  // The viewer goes through a fixed list: unmarking with "only marked" on must not move it
  const [viewList, setViewList] = useState([]);
  const viewIndex = viewList.findIndex((item) => item.path === viewing);

  const mark = useCallback((list, on) => setMarked((current) => {
    const next = new Set(current);
    list.forEach((item) => (on ? next.add(item.path) : next.delete(item.path)));
    return next;
  }), []);
  const decide = useCallback((item, remove) => mark([item], remove), [mark]);
  const showAt = useCallback((index) => setViewing(viewList[index].path), [viewList]);
  const closeViewer = useCallback(() => setViewing(null), []);
  const open = (item) => {
    setViewList(groups.flatMap(([, list]) => list));
    setViewing(item.path);
  };

  const chosen = items.filter((item) => marked.has(item.path));
  const busy = change.isRunning || search.isRunning;
  const removed = data?.removed;

  const start = async (what, request, fallback) => {
    setChanging(what);
    try {
      change.setTaskId((await request()).data.task_id);
    } catch (err) {
      toast.error(apiErrorMessage(err, fallback));
    }
  };
  const remove = () => {
    const onlyOne = chosen.filter(isOnlyCopy).length;
    const unchecked = chosen.filter(isUnchecked).length;
    const reduced = chosen.filter((item) => item.copies[0].reduced).length;
    const warnings = [
      onlyOne > 0 && `Atención: ${files(onlyOne)} solo están en un disco de backup.`,
      unchecked > 0 && `Atención: ${files(unchecked)} están en discos sin conectar, así que no se puede comprobar ahora.`,
      reduced > 0 && `Atención: de ${files(reduced)}, el backup tiene la versión reducida, no la original.`,
    ].filter(Boolean);
    if (window.confirm(`¿Quitar del proyecto ${files(chosen.length)} (${size(totalSize(chosen))})?\n\n`
      + `${warnings.length ? `${warnings.join('\n')}\n\n` : ''}`
      + 'Se mueven a la carpeta cancellate del proyecto y se pueden devolver. Las copias de los discos de backup no se tocan.')) {
      start('remove', () => catalogAPI.removeInBackup(folderId, chosen.map((item) => item.path)), 'No se han podido quitar');
    }
  };
  const restore = (paths = null) => start(
    'restore', () => catalogAPI.restoreInBackup(folderId, paths), 'No se han podido devolver al proyecto');

  const outcome = FINISHED.includes(change.status) ? change.result : null;

  return (
    <div className="archive-page archive-wide">
      {sending && <ProjectBackupDialog folderId={folderId} name={name || 'este proyecto'} onClose={() => setSending(false)} />}
      {viewIndex >= 0 && (
        <Viewer
          key={viewing}
          folderId={folderId}
          items={viewList}
          index={viewIndex}
          marked={marked.has(viewing)}
          onIndex={showAt}
          onDecide={decide}
          onClose={closeViewer}
        />
      )}
      <div className="header">
        <div className="archive-title">
          <button type="button" className="btn btn-secondary archive-back" onClick={() => navigate('/')} aria-label="Volver al inicio">
            <ArrowLeft size={18} />
          </button>
          <h1>Ya están en el backup{name && `: «${name}»`}</h1>
        </div>
        <div className="archive-title">
          <button type="button" className="btn btn-secondary" onClick={() => navigate(`/gallery/${folderId}`)}>
            <Image size={18} /> Galería
          </button>
          <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => setSending(true)}>
            <HardDriveUpload size={18} /> Enviar a los backups
          </button>
        </div>
      </div>

      <div className="archive-content">
        <p className="archive-muted">
          Archivos del proyecto que algún disco de backup ya tiene, en la carpeta que sea. Haz clic en uno para verlo al lado
          de su copia y marca los que quieras quitar. Los discos de backup no se tocan.
        </p>
        {(error || search.error || change.error) && (
          <p className="dialog-warn-text">
            {error || search.error || change.error}{' '}
            <button type="button" className="archive-chip" onClick={look}>Volver a mirar</button>
          </p>
        )}
        {(search.isRunning || change.isRunning) && (
          <div className="dialog-progress in-backup-progress">
            <div className="review-progress"><span style={{ width: `${change.isRunning ? change.progress : search.progress}%` }} /></div>
            <span className="archive-muted">
              {!change.isRunning ? `Comparando el proyecto con los discos… ${search.progress}%`
                : `${changing === 'restore' ? 'Devolviéndolos al proyecto' : 'Comprobando los discos y quitándolos del proyecto'}… ${change.progress}%`}
            </span>
          </div>
        )}
        {outcome?.moved && (
          <div className="dialog-plan in-backup-outcome">
            <span>
              {changing === 'restore' ? `Devueltos al proyecto: ${files(outcome.moved.length)}.`
                : `Quitados del proyecto: ${files(outcome.moved.length)}.`}
              {outcome.cancelled && ' Parado antes de terminar.'}
              {changing === 'remove' && outcome.moved.length > 0 && (
                <>{' '}<button type="button" className="archive-chip" disabled={busy} onClick={() => restore(outcome.moved)}>
                  <RotateCcw size={14} /> Deshacer
                </button></>
              )}
            </span>
            {outcome.error_count > 0 && (
              <details>
                <summary className="dialog-warn-text">Sin mover por un error: {files(outcome.error_count)}</summary>
                {outcome.errors.map((e) => <div key={e.path} className="archive-muted">{e.path}: {e.error}</div>)}
              </details>
            )}
          </div>
        )}

        {data && (
          <>
            {items.length > 0 ? (
              <div className="in-backup-bar">
                <span className="compare-files-views">
                  {KINDS.filter(([key]) => !key || counts[key] > 0).map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      className={`archive-chip ${kind === key ? 'active' : ''}`}
                      onClick={() => setKind(key)}
                    >
                      {label} ({counts[key].toLocaleString()})
                    </button>
                  ))}
                  <label className="archive-check">
                    <input type="checkbox" checked={onlyMarked} onChange={(e) => setOnlyMarked(e.target.checked)} /> Solo las marcadas
                  </label>
                </span>
                <span className="compare-files-views">
                  {chosen.length > 0 && (
                    <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => setMarked(new Set())}>
                      Desmarcar todo
                    </button>
                  )}
                  <button type="button" className="btn btn-primary" disabled={busy || chosen.length === 0} onClick={remove}>
                    <Trash2 size={16} />
                    {chosen.length > 0 ? ` Quitar ${files(chosen.length)} (${size(totalSize(chosen))})` : ' Quitar los marcados'}
                  </button>
                </span>
              </div>
            ) : <p>Ningún archivo del proyecto está en los discos de backup.</p>}

            {groups.map(([folder, list]) => {
              const all = list.every((item) => marked.has(item.path));
              return (
                <section key={folder} className="in-backup-group">
                  <div className="in-backup-group-head">
                    <strong>{folder || 'Carpeta principal del disco'}</strong>
                    <span className="archive-muted">{files(list.length)} · {size(totalSize(list))}</span>
                    <button type="button" className="archive-chip" disabled={busy} onClick={() => mark(list, !all)}>
                      {all ? 'Desmarcar' : 'Marcar'} {list.length === 1 ? 'este' : `estos ${list.length.toLocaleString()}`}
                    </button>
                  </div>
                  <div className="compare-grid">
                    {list.map((item) => (
                      <Card
                        key={item.path}
                        item={item}
                        marked={marked.has(item.path)}
                        onToggle={() => mark([item], !marked.has(item.path))}
                        onOpen={() => open(item)}
                      />
                    ))}
                  </div>
                </section>
              );
            })}
            {onlyMarked && groups.length === 0 && items.length > 0 && <p className="archive-muted">No has marcado ninguno.</p>}

            {Object.keys(data.left_out).length > 0 && (
              <section className="videos-section">
                <strong>No se ofrecen</strong>
                {Object.entries(data.left_out).map(([reason, count]) => (
                  <div key={reason} className="archive-muted">{LEFT_OUT[reason](count)}</div>
                ))}
              </section>
            )}
            {removed?.files > 0 && (
              <section className="videos-section">
                <strong>Ya quitados: {files(removed.files)}, {size(removed.bytes)}</strong>
                <div className="archive-muted">
                  Siguen en la carpeta <code>cancellate</code> del proyecto. El espacio se libera al borrarlos de ahí a mano.
                </div>
                <button type="button" className="archive-chip in-backup-restore" disabled={busy} onClick={() => restore()}>
                  <RotateCcw size={14} /> Devolver todos al proyecto
                </button>
              </section>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export default ProjectInBackup;
