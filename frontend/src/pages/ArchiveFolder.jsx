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
  return value ? new Date(value).toLocaleDateString() : '';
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
      title={file.favorite ? 'Favorite (on every disk). Click to unmark.' : 'Mark as favorite (on every disk)'}
      aria-pressed={file.favorite}
      aria-label={file.favorite ? 'Unmark favorite' : 'Mark as favorite'}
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
        ? 'Discarded: it goes to the trash of every disk when the changes are applied. Click to keep it.'
        : 'Discard (to the trash of every disk when the changes are applied)'}
      aria-pressed={file.discarded}
      aria-label={file.discarded ? 'Keep it' : 'Discard'}
    >
      {file.discarded ? <Undo2 size={iconSize} /> : <Trash2 size={iconSize} />}
    </button>
  );
}

function Badges({ file }) {
  return (
    <>
      {file.kind === 'video' && <span className="compare-video-badge"><PlayCircle size={16} /></span>}
      {file.discarded && <span className="folder-badge discarded">to the trash</span>}
      {!file.discarded && file.reduced && (
        <span className="folder-badge reduced" title={{
          applied: 'This file is the smaller version',
          rescued: 'What could be rescued of a damaged photo (the damaged file is kept in _dañados)',
        }[file.reduced] || 'Minimized: the smaller version goes to the disks when the changes are applied'}
        >
          {{ applied: 'smaller', rescued: 'rescued' }[file.reduced] || 'to minimize'}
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
          {file.discarded && <span className="dialog-warn-text">[to the trash] </span>}
          {file.rel_path}
        </span>
        <span className="archive-muted">
          {index + 1} / {files.length} · {shortDate(file.date_taken)} {file.size ? `· ${formatFileSize(file.size)}` : ''}
          {file.similar > 0 && ' · looks like the ones beside it'}
          {useThumb && (connected ? ' · thumbnail (format the browser cannot show)' : ` · thumbnail: connect «${volume}» to see it full size`)}
        </span>
        <OpenInExplorer volume={volume} path={file.rel_path} connected={connected} label="Show in folder" />
        <button type="button" className="archive-chip" onClick={onClose} aria-label="Close"><X size={18} /></button>
      </div>
      <button type="button" className="folder-viewer-nav prev" onClick={(e) => { e.stopPropagation(); onMove(-1); }} aria-label="Previous">
        <ChevronLeft size={36} />
      </button>
      <div className={`folder-viewer-frame${file.discarded ? ' is-discarded' : ''}`} onClick={(e) => e.stopPropagation()}>
        {failed ? (
          <span className="archive-muted"><ImageOff size={48} /><br />No picture</span>
        ) : video && !useThumb ? (
          <video src={src} poster={thumb} controls autoPlay preload="metadata" onError={() => setUseThumb(true)} />
        ) : (
          <img src={src} alt={file.rel_path} onError={() => (useThumb ? setFailed(true) : setUseThumb(true))} />
        )}
      </div>
      <button type="button" className="folder-viewer-nav next" onClick={(e) => { e.stopPropagation(); onMove(1); }} aria-label="Next">
        <ChevronRight size={36} />
      </button>
      <div className="folder-viewer-help archive-muted">
        F: favorite · D: discard (or keep again) · ← →: previous / next · Esc: close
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
        Not yet on the disks:{' '}
        {disks.map(([name, c]) => (
          <span key={name} className={c.connected ? '' : 'archive-muted'}>
            {name}{c.connected ? '' : ' (not connected)'}: {[
              c.reduce ? `${c.reduce.toLocaleString()} smaller (saves ${size(c.saves)})` : null,
              c.trash ? `${c.trash.toLocaleString()} to the trash` : null,
              c.rescue ? `${c.rescue.toLocaleString()} rescued in place of the damaged ones` : null,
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
        title="On the connected disks: the smaller versions take the place of the originals (moved to _originales_reemplazados), the rescued photos take the place of the damaged ones (moved to _dañados) and the discarded files go to _papelera. Unplugged disks get it later (Sync disks does it too)."
      >
        {applying ? `Applying… ${progress}%` : 'Apply on the connected disks'}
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
      toast.error(apiErrorMessage(error, 'Cannot load the photos of this folder'));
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
      toast.success(`${r.reduced} photos minimized (saves ${size(r.saved_bytes)})`
        + (r.not_worth ? `, ${r.not_worth} not worth it` : '') + (r.failed ? `, ${r.failed} failed` : ''));
      load();
    } else if (minimizeStatus === 'failed') {
      toast.error(minimizeTask.error || 'Could not minimize the folder');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [minimizeStatus, minimizeResult]);

  const applyStatus = applyTask.status;
  const applyResult = applyTask.result;
  useEffect(() => {
    if (applyStatus === 'completed' && applyResult) {
      const r = applyResult;
      const message = `On the disks: ${r.replaced} replaced by their smaller version (saves ${size(r.saved_bytes)}), `
        + `${r.trashed} moved to the trash`;
      if (r.error_count) {
        toast.error(`${message}; ${r.error_count} failed: ${r.errors[0]?.path}: ${r.errors[0]?.error}`);
      } else {
        toast.success(message);
      }
      load();
    } else if (applyStatus === 'failed') {
      toast.error(applyTask.error || 'Could not apply the changes');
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
      toast.error(apiErrorMessage(error, 'Cannot save the favorite'));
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
      toast.error(apiErrorMessage(error, 'Cannot save it'));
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
          toast.success(`«${path.split('/').pop() || volume}» looked at. Next: ${next}`);
          goTo(next);
          return;
        }
        toast.success('Every folder of this disk has been looked at');
      }
      await load();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot save the review'));
    } finally {
      setBusy(false);
    }
  };

  const minimize = async () => {
    try {
      const preview = (await catalogAPI.minimizePreview(volume, path, recursive)).data;
      if (!preview.photos) {
        toast.info('Nothing to minimize: every JPEG photo here is a favorite, discarded, small or already minimized');
        return;
      }
      if (!window.confirm(
        `Minimize ${preview.photos} photos that are not favorites (${size(preview.bytes)})?\n\n`
        + `They are made smaller on the PC (at most ${preview.max_side} px, quality ${preview.quality}, `
        + 'keeping date, GPS and EXIF). Nothing changes on the disks until you apply the changes: '
        + 'then the smaller version takes the place of each original, on every disk, and the original '
        + 'is moved to _originales_reemplazados (not deleted). Until then it can be undone.',
      )) {
        return;
      }
      const response = await catalogAPI.minimize(volume, path, recursive);
      minimizeTask.setTaskId(response.data.task_id);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot minimize the folder'));
    }
  };

  const unminimize = async () => {
    try {
      const { cancelled } = (await catalogAPI.unminimize(volume, path, recursive)).data;
      toast.success(`Minimizing undone for ${cancelled} photos`);
      load();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot undo the minimizing'));
    }
  };

  const apply = async () => {
    try {
      const response = await catalogAPI.applyChanges();
      applyTask.setTaskId(response.data.task_id);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot apply the changes'));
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
            title="Back to the folders of the disk"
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
            title="Photo by photo, as in a project: F favorite, D discard, ← →"
          >
            <GalleryHorizontal size={18} /> Photo by photo
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(archiveUrl('similar', volume, path, recursive))}
            disabled={!all.some((f) => f.similar)}
            title="Photos taken one after another that look alike, side by side: keep the best (like Find Duplicates)"
          >
            <CopyIcon size={18} /> Similar
          </button>
          {data?.next_pending && data.next_pending !== path && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => goTo(data.next_pending)}
              title={`Next folder with photos not yet looked at: ${data.next_pending}`}
            >
              Next folder to look at <ArrowRight size={18} />
            </button>
          )}
          {toMinimize > 0 ? (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={unminimize}
              title="Keep the originals: undo the minimizing of the photos not yet on any disk"
            >
              <Undo2 size={18} /> Undo minimize
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={minimize}
              disabled={!connected || minimizeTask.isRunning || !all.length}
              title={connected
                ? 'Make the photos that are not favorites smaller (at most 3000 px), to replace the big ones on every disk'
                : `Connect «${volume}»: the photos are read from it`}
            >
              <Minimize2 size={18} />
              {minimizeTask.isRunning ? `Minimizing… ${minimizeTask.progress}%` : 'Minimize the rest'}
            </button>
          )}
          {done ? (
            <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => markReviewed(false)}>
              <Undo2 size={18} /> Not looked at
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !all.length}
              onClick={() => markReviewed(true)}
              title="Its photos count as looked at in search of favorites, on every disk. Then go to the next folder."
            >
              <CheckCheck size={18} /> Looked at: next folder
            </button>
          )}
        </div>
      </div>

      <div className="archive-content">
        <PendingChanges changes={changes} applying={applyTask.isRunning} progress={applyTask.progress} onApply={apply} />

        <div className="archive-toolbar">
          <span>
            {all.length.toLocaleString()} photos and videos · <Star size={14} className="favorite-inline" fill="currentColor" />{' '}
            {favorites.toLocaleString()} favorites
            {discarded > 0 && ` · ${discarded.toLocaleString()} discarded`}
            {toMinimize > 0 && ` · ${toMinimize.toLocaleString()} minimized`}
            {' · '}
            {done ? <span className="reviewed-label">looked at</span> : `${reviewed.toLocaleString()} of ${all.length.toLocaleString()} looked at`}
            {data && all.length >= data.limit && <span className="dialog-warn-text"> · only the first {data.limit}</span>}
          </span>
          <div className="archive-controls">
            <label className="archive-check">
              <input type="checkbox" checked={recursive} onChange={(e) => goTo(path, e.target.checked)} />
              Include subfolders
            </label>
            <label className="archive-check">
              <input type="checkbox" checked={onlyFavorites} onChange={(e) => setOnlyFavorites(e.target.checked)} />
              Only favorites
            </label>
          </div>
        </div>

        {!data && <div className="gallery-loading"><div className="spinner"></div></div>}
        {data && files.length === 0 && (
          <p className="archive-muted">
            {onlyFavorites ? 'No favorites here yet.' : 'This folder has no photos or videos of its own: try «Include subfolders».'}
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
                title={file.similar ? `${file.rel_path}\nLooks like the ones beside it (same colour line)` : file.rel_path}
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
