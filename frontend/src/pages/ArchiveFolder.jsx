import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft, ArrowRight, CheckCheck, ChevronLeft, ChevronRight, Copy as CopyIcon, GalleryHorizontal, HardDriveDownload,
  ImageOff, Minimize2, PlayCircle, Star, Trash2, Undo2, X,
} from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { archiveUrl } from './ArchiveReview';
import { useToast } from '../components/Toast';
import useBackgroundTask from '../hooks/useBackgroundTask';
import OpenInExplorer from '../components/OpenInExplorer';
import { formatFileSize } from '../utils/format';
import './ArchiveCompare.css';
import './ArchiveFolder.css';

function shortDate(value) {
  return value ? new Date(value).toLocaleDateString('es-ES') : '';
}

function size(bytes) {
  return formatFileSize(bytes) === 'N/A' ? '0 B' : formatFileSize(bytes);
}

// Photos that look alike, taken one after another, share a colour
function similarColor(group) {
  return `hsl(${(group * 67) % 360} 70% 60%)`;
}

function Thumb({ file }) {
  const [failed, setFailed] = useState(false);
  return failed ? (
    <ImageOff size={28} className="archive-muted" />
  ) : (
    <img src={catalogImages.thumb(file.sha256)} alt={file.rel_path} loading="lazy" onError={() => setFailed(true)} />
  );
}

function StarButton({ file, onToggle, size: iconSize = 18 }) {
  return (
    <button
      type="button"
      className={`favorite-star${file.favorite ? ' on' : ''}`}
      onClick={(e) => {
        e.stopPropagation();
        onToggle(file);
      }}
      title={file.favorite ? 'Favorita (en todos los discos). Haz clic para desmarcarla.' : 'Marcar como favorita (en todos los discos)'}
      aria-pressed={file.favorite}
      aria-label={file.favorite ? 'Desmarcar favorita' : 'Marcar como favorita'}
    >
      <Star size={iconSize} fill={file.favorite ? 'currentColor' : 'none'} />
    </button>
  );
}

function DiscardButton({ file, onToggle, size: iconSize = 18 }) {
  return (
    <button
      type="button"
      className={`discard-button${file.discarded ? ' on' : ''}`}
      onClick={(e) => {
        e.stopPropagation();
        onToggle(file);
      }}
      title={file.discarded
        ? 'Descartada: va a la papelera de cada disco al aplicar los cambios. Haz clic para quedártela.'
        : 'Descartar (a la papelera de cada disco al aplicar los cambios)'}
      aria-pressed={file.discarded}
      aria-label={file.discarded ? 'Quedármela' : 'Descartar'}
    >
      {file.discarded ? <Undo2 size={iconSize} /> : <Trash2 size={iconSize} />}
    </button>
  );
}

function Badges({ file }) {
  return (
    <>
      {file.kind === 'video' && <span className="compare-video-badge"><PlayCircle size={16} /></span>}
      {file.discarded && <span className="folder-badge discarded">a la papelera</span>}
      {!file.discarded && file.reduced && (
        <span className="folder-badge reduced" title={{
          applied: 'Este archivo es la versión más pequeña',
          rescued: 'Lo que se ha podido rescatar de una foto dañada (el archivo dañado se guarda en _dañados)',
        }[file.reduced] || 'Minimizada: la versión más pequeña llega a los discos al aplicar los cambios'}
        >
          {{ applied: 'reducida', rescued: 'rescatada' }[file.reduced] || 'por minimizar'}
        </span>
      )}
    </>
  );
}

// The photo large: from its disk when connected, else the thumbnail of the PC. Mounted again (key) per photo.
function Viewer({ files, index, volume, connected, onMove, onClose, onFavorite, onDiscard }) {
  const file = files[index];
  const [useThumb, setUseThumb] = useState(!connected);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        onClose();
      } else if (e.key === 'ArrowRight') {
        onMove(1);
      } else if (e.key === 'ArrowLeft') {
        onMove(-1);
      } else if (e.key === 'f' || e.key === 'F') {
        onFavorite(file);
      } else if (e.key === 'd' || e.key === 'D' || e.key === 'Delete') {
        onDiscard(file);
      } else {
        return;
      }
      e.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [file, onMove, onClose, onFavorite, onDiscard]);

  const video = file.kind === 'video';
  const thumb = catalogImages.thumb(file.sha256);
  const src = useThumb ? thumb : catalogImages.original(volume, file.rel_path);
  return (
    <div className="folder-viewer" role="dialog" aria-modal="true" onClick={onClose}>
      <div className="folder-viewer-bar" onClick={(e) => e.stopPropagation()}>
        <StarButton file={file} onToggle={onFavorite} size={22} />
        <DiscardButton file={file} onToggle={onDiscard} size={22} />
        <span className="folder-viewer-path" title={file.rel_path}>
          {file.discarded && <span className="dialog-warn-text">[a la papelera] </span>}
          {file.rel_path}
        </span>
        <span className="archive-muted">
          {index + 1} / {files.length} · {shortDate(file.date_taken)} {file.size ? `· ${formatFileSize(file.size)}` : ''}
          {file.similar > 0 && ' · se parece a las de al lado'}
          {useThumb && (connected ? ' · miniatura (el navegador no puede mostrar este formato)' : ` · miniatura: conecta «${volume}» para verla a tamaño completo`)}
        </span>
        <OpenInExplorer volume={volume} path={file.rel_path} connected={connected} label="Mostrar en la carpeta" />
        <button type="button" className="archive-chip" onClick={onClose} aria-label="Cerrar"><X size={18} /></button>
      </div>
      <button type="button" className="folder-viewer-nav prev" onClick={(e) => { e.stopPropagation(); onMove(-1); }} aria-label="Anterior">
        <ChevronLeft size={36} />
      </button>
      <div className={`folder-viewer-frame${file.discarded ? ' is-discarded' : ''}`} onClick={(e) => e.stopPropagation()}>
        {failed ? (
          <span className="archive-muted"><ImageOff size={48} /><br />Sin imagen</span>
        ) : video && !useThumb ? (
          <video src={src} poster={thumb} controls autoPlay preload="metadata" onError={() => setUseThumb(true)} />
        ) : (
          <img src={src} alt={file.rel_path} onError={() => (useThumb ? setFailed(true) : setUseThumb(true))} />
        )}
      </div>
      <button type="button" className="folder-viewer-nav next" onClick={(e) => { e.stopPropagation(); onMove(1); }} aria-label="Siguiente">
        <ChevronRight size={36} />
      </button>
      <div className="folder-viewer-help archive-muted">
        F: favorita · D: descartar (o quedármela otra vez) · ← →: anterior / siguiente · Esc: cerrar
      </div>
    </div>
  );
}

// What applying the decisions would still do on each disk, and the button to do it on the connected ones
export function PendingChanges({ changes, applying, progress, onApply }) {
  const disks = Object.entries(changes || {});
  if (!disks.length) {
    return null;
  }
  const connected = disks.some(([, c]) => c.connected);
  return (
    <div className="folder-changes">
      <HardDriveDownload size={18} />
      <span>
        Aún no está en los discos:{' '}
        {disks.map(([name, c]) => (
          <span key={name} className={c.connected ? '' : 'archive-muted'}>
            {name}{c.connected ? '' : ' (sin conectar)'}: {[
              c.reduce ? `${c.reduce.toLocaleString()} más pequeñas (ahorra ${size(c.saves)})` : null,
              c.trash ? `${c.trash.toLocaleString()} a la papelera` : null,
              c.rescue ? `${c.rescue.toLocaleString()} rescatadas en lugar de las dañadas` : null,
            ].filter(Boolean).join(', ')}
            {'; '}
          </span>
        ))}
      </span>
      <button
        type="button"
        className="btn btn-secondary"
        disabled={!connected || applying}
        onClick={onApply}
        title="En los discos conectados: las versiones pequeñas ocupan el sitio de los originales (que se mueven a _originales_reemplazados), las fotos rescatadas ocupan el de las dañadas (que se mueven a _dañados) y los archivos descartados van a _papelera. Los discos sin conectar se ponen al día después (Sincronizar discos también lo hace)."
      >
        {applying ? `Aplicando… ${progress}%` : 'Aplicar en los discos conectados'}
      </button>
    </div>
  );
}

// A folder of a catalogued disk: choose its favorites, discard, minimize the rest, mark it as looked at
function ArchiveFolder() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const volume = searchParams.get('volume');
  const path = searchParams.get('path') || '';
  const recursive = searchParams.get('sub') === '1';
  const [data, setData] = useState(null);
  const [connected, setConnected] = useState(false);
  const [onlyFavorites, setOnlyFavorites] = useState(false);
  const [viewing, setViewing] = useState(null);
  const [busy, setBusy] = useState(false);
  const [changes, setChanges] = useState(null);
  const minimizeTask = useBackgroundTask();
  const applyTask = useBackgroundTask();

  const load = useCallback(async () => {
    try {
      const response = await catalogAPI.folderFiles(volume, path, recursive);
      setData(response.data);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se pueden cargar las fotos de esta carpeta'));
    }
    catalogAPI.changes().then((response) => setChanges(response.data)).catch(() => setChanges(null));
  }, [volume, path, recursive, toast]);

  useEffect(() => {
    setData(null);
    setViewing(null);
    load();
  }, [load]);

  useEffect(() => {
    catalogAPI.volumes()
      .then((response) => setConnected(!!response.data.find((v) => v.name === volume)?.connected))
      .catch(() => setConnected(false));
  }, [volume]);

  // When a background task ends, show its result and reload the marks
  const minimizeStatus = minimizeTask.status;
  const minimizeResult = minimizeTask.result;
  useEffect(() => {
    if (minimizeStatus === 'completed' && minimizeResult) {
      const r = minimizeResult;
      toast.success(`${r.reduced} fotos minimizadas (ahorra ${size(r.saved_bytes)})`
        + (r.not_worth ? `, ${r.not_worth} no merecían la pena` : '') + (r.failed ? `, ${r.failed} han fallado` : ''));
      load();
    } else if (minimizeStatus === 'failed') {
      toast.error(minimizeTask.error || 'No se ha podido minimizar la carpeta');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [minimizeStatus, minimizeResult]);

  const applyStatus = applyTask.status;
  const applyResult = applyTask.result;
  useEffect(() => {
    if (applyStatus === 'completed' && applyResult) {
      const r = applyResult;
      const message = `En los discos: ${r.replaced} sustituidas por su versión más pequeña (ahorra ${size(r.saved_bytes)}), `
        + `${r.trashed} movidas a la papelera`;
      if (r.error_count) {
        toast.error(`${message}; ${r.error_count} han fallado: ${r.errors[0]?.path}: ${r.errors[0]?.error}`);
      } else {
        toast.success(message);
      }
      load();
    } else if (applyStatus === 'failed') {
      toast.error(applyTask.error || 'No se han podido aplicar los cambios');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applyStatus, applyResult]);

  const files = useMemo(
    () => (data?.files || []).filter((f) => !onlyFavorites || f.favorite),
    [data, onlyFavorites],
  );
  const all = data?.files || [];
  const favorites = all.filter((f) => f.favorite).length;
  const discarded = all.filter((f) => f.discarded).length;
  const toMinimize = all.filter((f) => f.reduced === 'pending').length;
  const reviewed = all.filter((f) => f.reviewed).length;
  const done = all.length > 0 && reviewed === all.length;

  // The same content may be twice in the folder: both change
  const patch = (assetId, fields) => setData((current) => current && {
    ...current,
    files: current.files.map((f) => (f.asset_id === assetId ? { ...f, ...fields } : f)),
  });

  const toggleFavorite = useCallback(async (file) => {
    const before = { favorite: file.favorite, discarded: file.discarded, reduced: file.reduced };
    const favorite = !file.favorite;
    // A favorite is kept whole: no longer discarded, and not minimized
    patch(file.asset_id, favorite
      ? { favorite, discarded: false, reduced: file.reduced === 'pending' ? '' : file.reduced }
      : { favorite });
    try {
      await catalogAPI.setFavorites([file.asset_id], favorite);
    } catch (error) {
      patch(file.asset_id, before);
      toast.error(apiErrorMessage(error, 'No se puede guardar la favorita'));
    }
  }, [toast]);

  const toggleDiscard = useCallback(async (file) => {
    const before = { favorite: file.favorite, discarded: file.discarded, reduced: file.reduced };
    const value = !file.discarded;
    patch(file.asset_id, value
      ? { discarded: true, favorite: false, reduced: file.reduced === 'pending' ? '' : file.reduced }
      : { discarded: false });
    try {
      await catalogAPI.discard([file.asset_id], value);
    } catch (error) {
      patch(file.asset_id, before);
      toast.error(apiErrorMessage(error, 'No se puede guardar'));
    }
  }, [toast]);

  const goTo = (nextPath, sub = false) => {
    setSearchParams({ volume, path: nextPath, ...(sub ? { sub: '1' } : {}) });
  };

  const markReviewed = async (value) => {
    setBusy(true);
    try {
      await catalogAPI.reviewFavorites(volume, path, value, recursive);
      if (value) {
        const next = (await catalogAPI.nextPendingFolder(volume, path)).data.path;
        if (next && next !== path) {
          toast.success(`«${path.split('/').pop() || volume}» mirada. Siguiente: ${next}`);
          goTo(next);
          return;
        }
        toast.success('Ya has mirado todas las carpetas de este disco');
      }
      await load();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se puede guardar la revisión'));
    } finally {
      setBusy(false);
    }
  };

  const minimize = async () => {
    try {
      const preview = (await catalogAPI.minimizePreview(volume, path, recursive)).data;
      if (!preview.photos) {
        toast.info('Nada que minimizar: todas las fotos JPEG de aquí son favoritas, están descartadas, son pequeñas o ya están minimizadas');
        return;
      }
      if (!window.confirm(
        `¿Minimizar ${preview.photos} fotos que no son favoritas (${size(preview.bytes)})?\n\n`
        + `Se hacen más pequeñas en el PC (como máximo ${preview.max_side} px, calidad ${preview.quality}, `
        + 'conservando la fecha, el GPS y el EXIF). En los discos no cambia nada hasta que apliques los cambios: '
        + 'entonces la versión pequeña ocupa el sitio de cada original, en todos los discos, y el original '
        + 'se mueve a _originales_reemplazados (no se borra). Hasta entonces se puede deshacer.',
      )) {
        return;
      }
      const response = await catalogAPI.minimize(volume, path, recursive);
      minimizeTask.setTaskId(response.data.task_id);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se puede minimizar la carpeta'));
    }
  };

  const unminimize = async () => {
    try {
      const { cancelled } = (await catalogAPI.unminimize(volume, path, recursive)).data;
      toast.success(`Deshecho el minimizado de ${cancelled} fotos`);
      load();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se puede deshacer el minimizado'));
    }
  };

  const apply = async () => {
    try {
      const response = await catalogAPI.applyChanges();
      applyTask.setTaskId(response.data.task_id);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se pueden aplicar los cambios'));
    }
  };

  const move = useCallback((step) => {
    setViewing((current) => (current === null ? null : (current + step + files.length) % files.length));
  }, [files.length]);
  const closeViewer = useCallback(() => setViewing(null), []);

  const name = path.split('/').pop() || volume;
  let lastFolder = null;

  return (
    <div className="archive-page">
      <div className="header">
        <div className="archive-title">
          <button
            type="button"
            className="btn btn-secondary archive-back"
            onClick={() => navigate(`/archive?disk=${encodeURIComponent(volume)}`)}
            title="Volver a las carpetas del disco"
          >
            <ArrowLeft size={18} />
          </button>
          <div>
            <h1>{name}</h1>
            <div className="archive-muted folder-path">{volume}: {path || '/'}</div>
          </div>
        </div>
        <div className="archive-title">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(archiveUrl('review', volume, path, recursive))}
            disabled={!all.length}
            title="Foto a foto, como en un proyecto: F favorita, D descartar, ← →"
          >
            <GalleryHorizontal size={18} /> Foto a foto
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(archiveUrl('similar', volume, path, recursive))}
            disabled={!all.some((f) => f.similar)}
            title="Fotos parecidas hechas seguidas, lado a lado: quédate con la mejor (como en Buscar duplicados)"
          >
            <CopyIcon size={18} /> Parecidas
          </button>
          {data?.next_pending && data.next_pending !== path && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => goTo(data.next_pending)}
              title={`Siguiente carpeta con fotos sin mirar: ${data.next_pending}`}
            >
              Siguiente carpeta por mirar <ArrowRight size={18} />
            </button>
          )}
          {toMinimize > 0 ? (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={unminimize}
              title="Conservar los originales: deshacer el minimizado de las fotos que aún no están en ningún disco"
            >
              <Undo2 size={18} /> Deshacer minimizado
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={minimize}
              disabled={!connected || minimizeTask.isRunning || !all.length}
              title={connected
                ? 'Hacer más pequeñas las fotos que no son favoritas (como máximo 3000 px), para sustituir a las grandes en todos los discos'
                : `Conecta «${volume}»: las fotos se leen de él`}
            >
              <Minimize2 size={18} />
              {minimizeTask.isRunning ? `Minimizando… ${minimizeTask.progress}%` : 'Minimizar el resto'}
            </button>
          )}
          {done ? (
            <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => markReviewed(false)}>
              <Undo2 size={18} /> Marcar como no mirada
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !all.length}
              onClick={() => markReviewed(true)}
              title="Sus fotos cuentan como miradas en busca de favoritas, en todos los discos. Después pasa a la carpeta siguiente."
            >
              <CheckCheck size={18} /> Mirada: siguiente carpeta
            </button>
          )}
        </div>
      </div>

      <div className="archive-content">
        <PendingChanges changes={changes} applying={applyTask.isRunning} progress={applyTask.progress} onApply={apply} />

        <div className="archive-toolbar">
          <span>
            {all.length.toLocaleString()} fotos y vídeos · <Star size={14} className="favorite-inline" fill="currentColor" />{' '}
            {favorites.toLocaleString()} favoritas
            {discarded > 0 && ` · ${discarded.toLocaleString()} descartadas`}
            {toMinimize > 0 && ` · ${toMinimize.toLocaleString()} minimizadas`}
            {' · '}
            {done ? <span className="reviewed-label">mirada</span> : `${reviewed.toLocaleString()} de ${all.length.toLocaleString()} miradas`}
            {data && all.length >= data.limit && <span className="dialog-warn-text"> · solo las primeras {data.limit}</span>}
          </span>
          <div className="archive-controls">
            <label className="archive-check">
              <input type="checkbox" checked={recursive} onChange={(e) => goTo(path, e.target.checked)} />
              Incluir subcarpetas
            </label>
            <label className="archive-check">
              <input type="checkbox" checked={onlyFavorites} onChange={(e) => setOnlyFavorites(e.target.checked)} />
              Solo favoritas
            </label>
          </div>
        </div>

        {!data && <div className="gallery-loading"><div className="spinner"></div></div>}
        {data && files.length === 0 && (
          <p className="archive-muted">
            {onlyFavorites ? 'Aquí todavía no hay favoritas.' : 'Esta carpeta no tiene fotos ni vídeos propios: prueba con «Incluir subcarpetas».'}
          </p>
        )}

        <div className="compare-grid folder-grid">
          {files.map((file, index) => {
            const folder = file.rel_path.slice(0, file.rel_path.lastIndexOf('/'));
            const heading = recursive && folder !== lastFolder ? folder : null;
            lastFolder = folder;
            const classes = ['compare-card', 'folder-card'];
            if (file.favorite) {
              classes.push('is-favorite');
            }
            if (file.discarded) {
              classes.push('is-discarded');
            }
            return [
              heading !== null && (
                <div key={`h:${folder}`} className="folder-grid-heading">{folder.slice(path.length).replace(/^\//, '') || name}</div>
              ),
              <div
                key={file.rel_path}
                role="button"
                tabIndex={0}
                className={classes.join(' ')}
                style={file.similar ? { boxShadow: `inset 0 -3px 0 ${similarColor(file.similar)}` } : undefined}
                onClick={() => setViewing(index)}
                onKeyDown={(e) => e.key === 'Enter' && setViewing(index)}
                title={file.similar ? `${file.rel_path}\nSe parece a las de al lado (línea del mismo color)` : file.rel_path}
              >
                <div className="compare-thumb">
                  <Thumb file={file} />
                  <Badges file={file} />
                  <StarButton file={file} onToggle={toggleFavorite} />
                  <DiscardButton file={file} onToggle={toggleDiscard} />
                </div>
                <div className="compare-card-name">{file.rel_path.split('/').pop()}</div>
                <div className="archive-muted">{shortDate(file.date_taken)}</div>
              </div>,
            ];
          })}
        </div>
      </div>

      {viewing !== null && files[viewing] && (
        <Viewer
          key={files[viewing].rel_path}
          files={files}
          index={viewing}
          volume={volume}
          connected={connected}
          onMove={move}
          onClose={closeViewer}
          onFavorite={toggleFavorite}
          onDiscard={toggleDiscard}
        />
      )}
    </div>
  );
}

export default ArchiveFolder;
