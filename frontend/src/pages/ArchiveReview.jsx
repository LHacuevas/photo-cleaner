import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, CheckCheck, Copy, LayoutGrid, Star, Trash2, Undo2, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import BatchActionBar from '../components/BatchActionBar';
import { LoupeButton } from '../components/Loupe';
import PhotoViewer from '../components/PhotoViewer';
import ProgressBar from '../components/ProgressBar';
import ThumbnailStrip from '../components/ThumbnailStrip';
import Timeline from '../components/Timeline';
import { useToast } from '../components/Toast';
import useLoupe from '../hooks/useLoupe';
import useStripWindow from '../hooks/useStripWindow';
import { DuplicateReview } from './Compare';
import './Gallery.css';

// Reviewing a folder of a catalogued disk the way a project folder is reviewed: photo by photo
// (ArchiveReview, like the gallery) and the photos taken one after another that look alike
// (ArchiveSimilar, like Find Duplicates). The marks are on the content in the catalog, so they hold
// on every disk; nothing is written to a disk until the changes are applied (from the grid view).

const SORT_STORAGE_KEY = 'archive.review.sort';
// Groups of similar photos already settled (asset ids): a convenience of this browser, so that a
// group skipped or resolved is not proposed again. Losing it only brings those groups back.
const SIMILAR_REVIEWED_KEY = 'archive.similarReviewed';

export function archiveUrl(page, volume, path, recursive = false) {
  const params = new URLSearchParams({ volume, path });
  if (recursive) {
    params.set('sub', '1');
  }
  return `/archive/${page}?${params.toString()}`;
}

function storedSort() {
  try {
    return localStorage.getItem(SORT_STORAGE_KEY) === 'name' ? 'name' : 'date';
  } catch {
    return 'date';
  }
}

function readSimilarReviewed() {
  try {
    return new Set(JSON.parse(localStorage.getItem(SIMILAR_REVIEWED_KEY) || '[]'));
  } catch {
    return new Set();
  }
}

function addSimilarReviewed(assetIds) {
  try {
    const reviewed = readSimilarReviewed();
    assetIds.forEach((id) => reviewed.add(id));
    localStorage.setItem(SIMILAR_REVIEWED_KEY, JSON.stringify([...reviewed]));
  } catch {
    // private mode or storage full: the group may be proposed again next time
  }
}

// The runs of similar photos of the folder (the backend numbers them in `similar`): only photos,
// not discarded, each content once (discarding one copy would discard the photo itself)
export function similarGroups(files, reviewed = new Set()) {
  const runs = new Map();
  files.forEach((file) => {
    if (!file.similar || file.kind !== 'photo' || file.discarded) {
      return;
    }
    const run = runs.get(file.similar) || [];
    if (!run.some((item) => item.asset_id === file.asset_id)) {
      run.push(file);
    }
    runs.set(file.similar, run);
  });
  return [...runs.values()]
    .filter((run) => run.length > 1 && !run.every((file) => reviewed.has(file.asset_id)))
    .map((run) => ({ id: run.map((file) => file.asset_id).join('-'), files: run }));
}

const basename = (relPath) => relPath.slice(relPath.lastIndexOf('/') + 1);
const folderOf = (relPath) => relPath.slice(0, Math.max(0, relPath.lastIndexOf('/')));

// A file of the catalog as the gallery components expect a photo
function asPhoto(file) {
  return {
    ...file,
    id: file.rel_path,
    filename: basename(file.rel_path),
    filepath: file.rel_path,
    is_favorite: file.favorite,
    is_discarded: file.discarded,
    is_video: file.kind === 'video',
    has_thumb: true,
    has_web: false,
  };
}

// Whether the disk is connected (the full-size pictures come from it); null until known
function useConnected(volume) {
  const [connected, setConnected] = useState(null);
  useEffect(() => {
    setConnected(null);
    catalogAPI.volumes()
      .then((response) => setConnected(!!response.data.find((v) => v.name === volume)?.connected))
      .catch(() => setConnected(false));
  }, [volume]);
  return connected;
}

function useFolderParams() {
  const [searchParams] = useSearchParams();
  return {
    volume: searchParams.get('volume'),
    path: searchParams.get('path') || '',
    recursive: searchParams.get('sub') === '1',
    favoritesOnly: searchParams.get('favorites') === '1',
  };
}

function ArchiveReview() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const { volume, path, recursive, favoritesOnly } = useFolderParams();
  const connected = useConnected(volume);

  const [data, setData] = useState(null);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [sortMode, setSortMode] = useState(storedSort);
  const [selectedIds, setSelectedIds] = useState(new Set());
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  // The photo to show once the list is in its new order (or filter)
  const focusRef = useRef(null);

  const load = useCallback(async () => {
    try {
      const response = await catalogAPI.folderFiles(volume, path, recursive);
      setData(response.data);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot load the photos of this folder'));
      setData({ files: [], limit: 0 });
    }
  }, [volume, path, recursive, toast]);

  useEffect(() => {
    setData(null);
    setCurrentIndex(0);
    setSelectedIds(new Set());
    setNotice(null);
    load();
  }, [load]);

  const all = useMemo(() => data?.files || [], [data]);
  const photos = useMemo(() => {
    const list = all.filter((file) => !favoritesOnly || file.favorite).map(asPhoto);
    if (sortMode === 'date') {
      // Each subfolder keeps its photos together; inside it, by date (the undated last)
      return list.sort((a, b) => folderOf(a.rel_path).localeCompare(folderOf(b.rel_path))
        || (a.date_taken || '￿').localeCompare(b.date_taken || '￿')
        || a.rel_path.localeCompare(b.rel_path));
    }
    return list.sort((a, b) => a.rel_path.toLowerCase().localeCompare(b.rel_path.toLowerCase()));
  }, [all, favoritesOnly, sortMode]);

  useEffect(() => {
    if (focusRef.current === null || photos.length === 0) {
      return;   // (still loading: look for it once the list is there)
    }
    const index = photos.findIndex((photo) => photo.id === focusRef.current);
    focusRef.current = null;
    if (index >= 0) {
      setCurrentIndex(index);
    }
  }, [photos]);

  useEffect(() => {
    setCurrentIndex((prev) => Math.min(prev, Math.max(0, photos.length - 1)));
  }, [photos.length]);

  const viewIndex = Math.min(currentIndex, Math.max(0, photos.length - 1));
  const stripWindow = useStripWindow(viewIndex, photos.length);
  const current = photos[viewIndex];

  const favorites = all.filter((file) => file.favorite).length;
  const discarded = all.filter((file) => file.discarded).length;
  const lookedAt = all.filter((file) => file.reviewed).length;
  const done = all.length > 0 && lookedAt === all.length;
  const similarCount = useMemo(() => similarGroups(all, readSimilarReviewed()).length, [all]);

  // The same content may be twice in the folder: both change
  const patch = (assetIds, fields) => setData((currentData) => currentData && {
    ...currentData,
    files: currentData.files.map((file) => (assetIds.includes(file.asset_id) ? { ...file, ...fields } : file)),
  });
  const marksOf = (photo) => ({ favorite: photo.favorite, discarded: photo.discarded, reduced: photo.reduced });

  const toggleFavorite = async () => {
    if (!current) {
      return;
    }
    const photo = current;
    const favorite = !photo.favorite;
    // A favorite is kept whole: no longer discarded, and not minimized
    patch([photo.asset_id], favorite
      ? { favorite, discarded: false, reduced: photo.reduced === 'pending' ? '' : photo.reduced }
      : { favorite });
    try {
      await catalogAPI.setFavorites([photo.asset_id], favorite);
    } catch (error) {
      patch([photo.asset_id], marksOf(photo));
      toast.error(apiErrorMessage(error, 'Cannot save the favorite'));
    }
  };

  // D discards and goes on to the next photo (as deleting does in a project); on a discarded photo, keeps it
  const toggleDiscard = async () => {
    if (!current) {
      return;
    }
    const photo = current;
    const value = !photo.discarded;
    patch([photo.asset_id], value
      ? { discarded: true, favorite: false, reduced: photo.reduced === 'pending' ? '' : photo.reduced }
      : { discarded: false });
    if (value) {
      setNotice({ photo, filename: photo.filename,
        message: `${photo.filename}: to the trash of every disk when the changes are applied.` });
      if (viewIndex < photos.length - 1) {
        setCurrentIndex(viewIndex + 1);
      }
    } else if (notice?.photo.asset_id === photo.asset_id) {
      setNotice(null);
    }
    try {
      await catalogAPI.discard([photo.asset_id], value);
    } catch (error) {
      patch([photo.asset_id], marksOf(photo));
      setNotice(null);
      toast.error(apiErrorMessage(error, 'Cannot save it'));
    }
  };

  const undoDiscard = async () => {
    if (!notice) {
      return;
    }
    const { photo } = notice;
    setNotice(null);
    try {
      await catalogAPI.discard([photo.asset_id], false);
      patch([photo.asset_id], { discarded: false });
      focusRef.current = photo.id;
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot undo it'));
    }
  };

  const selectedPhotos = () => photos.filter((photo) => selectedIds.has(photo.id));

  const batchFavorite = async () => {
    const ids = [...new Set(selectedPhotos().map((photo) => photo.asset_id))];
    setBusy(true);
    try {
      await catalogAPI.setFavorites(ids, true);
      await load();
      setSelectedIds(new Set());
      toast.success(`${ids.length} marked as favorites`);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot save the favorites'));
    } finally {
      setBusy(false);
    }
  };

  const batchDiscard = async () => {
    const ids = [...new Set(selectedPhotos().map((photo) => photo.asset_id))];
    if (!window.confirm(`Discard ${ids.length} photos? They go to the trash of every disk when the changes are applied `
      + '(until then it can be undone, with D on each one).')) {
      return;
    }
    setBusy(true);
    try {
      await catalogAPI.discard(ids, true);
      await load();
      setSelectedIds(new Set());
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot discard them'));
    } finally {
      setBusy(false);
    }
  };

  const toggleSelection = (photoId) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(photoId)) {
        next.delete(photoId);
      } else {
        next.add(photoId);
      }
      return next;
    });
  };

  const handleSortChange = (mode) => {
    if (mode === sortMode) {
      return;
    }
    try {
      localStorage.setItem(SORT_STORAGE_KEY, mode);
    } catch {
      // private mode: the order still applies in this visit
    }
    focusRef.current = current?.id ?? null;
    setSortMode(mode);
  };

  const setParam = (key, on) => {
    focusRef.current = current?.id ?? null;
    const next = new URLSearchParams(searchParams);
    if (on) {
      next.set(key, '1');
    } else {
      next.delete(key);
    }
    setSearchParams(next);
  };

  const markLookedAt = async (value) => {
    setBusy(true);
    try {
      await catalogAPI.reviewFavorites(volume, path, value, recursive);
      if (!value) {
        await load();
        return;
      }
      const next = (await catalogAPI.nextPendingFolder(volume, path)).data.path;
      if (next && next !== path) {
        toast.success(`«${path.split('/').pop() || volume}» looked at. Next: ${next}`);
        navigate(archiveUrl('review', volume, next));
        return;
      }
      toast.success(`Every folder of ${volume} has been looked at in search of favorites`);
      navigate(`/archive?disk=${encodeURIComponent(volume)}`);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot save the review'));
    } finally {
      setBusy(false);
    }
  };

  const loupe = useLoupe();

  const move = (step) => setCurrentIndex((prev) => (prev + step + photos.length) % photos.length);

  // The listener is registered once and always calls the latest handlers
  const keyHandlersRef = useRef(null);
  keyHandlersRef.current = !data || photos.length === 0 ? null : {
    ArrowRight: () => move(1),
    ArrowLeft: () => move(-1),
    PageDown: () => setCurrentIndex((prev) => Math.min(photos.length - 1, prev + stripWindow.pageSize)),
    PageUp: () => setCurrentIndex((prev) => Math.max(0, prev - stripWindow.pageSize)),
    Home: () => setCurrentIndex(0),
    End: () => setCurrentIndex(photos.length - 1),
    f: toggleFavorite,
    '*': toggleFavorite,
    d: toggleDiscard,
    Delete: toggleDiscard,
    z: undoDiscard,
    l: loupe.toggle,
    '+': () => loupe.changeZoom(1),
    '-': () => loupe.changeZoom(-1),
  };

  useEffect(() => {
    const handleKeyPress = (event) => {
      if (event.target.closest?.('input, textarea, select, video, [contenteditable="true"]')
          || document.querySelector('.keyboard-shortcuts-overlay')) {
        return;
      }
      if (event.ctrlKey || event.altKey || event.metaKey) {
        return;
      }
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
      if (event.repeat && !['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown'].includes(key)) {
        return;
      }
      const handler = keyHandlersRef.current?.[key];
      if (handler) {
        if (key.startsWith('Page') || key === 'Home' || key === 'End') {
          event.preventDefault();
        }
        handler();
      }
    };
    window.addEventListener('keydown', handleKeyPress);
    return () => window.removeEventListener('keydown', handleKeyPress);
  }, []);

  const name = path.split('/').pop() || volume;
  const back = () => navigate(`/archive?disk=${encodeURIComponent(volume)}`);

  if (!data) {
    return (
      <div className="gallery-loading">
        <div className="spinner"></div>
        <p>Loading photos...</p>
      </div>
    );
  }

  if (photos.length === 0) {
    return (
      <div className="gallery-empty">
        <h2>{favoritesOnly ? 'No favorites here yet' : 'No photos here'}</h2>
        <p>
          {favoritesOnly
            ? 'Mark photos with the star (F).'
            : recursive ? 'This folder has no photos or videos.' : 'This folder has no photos or videos of its own.'}
        </p>
        <div className="gallery-actions">
          {favoritesOnly && <button className="btn btn-primary" onClick={() => setParam('favorites', false)}>Show all</button>}
          {!favoritesOnly && !recursive && (
            <button className="btn btn-primary" onClick={() => setParam('sub', true)}>Include subfolders</button>
          )}
          {data.next_pending && data.next_pending !== path && (
            <button className="btn btn-secondary" onClick={() => navigate(archiveUrl('review', volume, data.next_pending))}>
              Next folder to look at
            </button>
          )}
          <button className="btn btn-secondary" onClick={back}>Back to the folders</button>
        </div>
      </div>
    );
  }

  const fullSize = connected ? catalogImages.original(volume, current.rel_path) : catalogImages.thumb(current.sha256);
  const marks = [
    current.favorite && 'favorite',
    current.discarded && 'to the trash when the changes are applied',
    current.reduced === 'pending' && 'to minimize',
    current.reduced === 'applied' && 'already the smaller version',
    current.reduced === 'rescued' && 'rescued',
    current.reviewed && 'looked at',
  ].filter(Boolean);

  return (
    <div className="gallery-page">
      <div className="gallery-header">
        <button className="btn btn-secondary" onClick={back} title="Back to the folders of the disk">
          <ArrowLeft size={20} />
          Back
        </button>

        <div className="gallery-info">
          <h2 title={`${volume}: ${path || '/'}`}>{name}</h2>
          <ProgressBar current={viewIndex + 1} total={photos.length} />
          <span>
            <Star size={13} fill="currentColor" /> {favorites} · {discarded} to the trash
            {' · '}{done ? 'looked at' : `${lookedAt} of ${all.length} looked at`}
            {all.length >= data.limit && ` · only the first ${data.limit}`}
          </span>
        </div>

        <div className="gallery-actions">
          <button
            className="btn btn-primary"
            onClick={() => navigate(archiveUrl('similar', volume, path, recursive))}
            disabled={!similarCount}
            title="Photos taken one after another that look alike, side by side: keep the best (like Find Duplicates)"
          >
            <Copy size={20} />
            Similar ({similarCount})
          </button>

          <button
            className={`btn btn-secondary ${favoritesOnly ? 'btn-filter-active' : ''}`}
            onClick={() => setParam('favorites', !favoritesOnly)}
            title={favoritesOnly ? 'Show all photos' : 'Show only favorites'}
          >
            <Star size={20} fill={favoritesOnly ? 'currentColor' : 'none'} />
            Favorites
          </button>

          <label className="archive-check" title="Also the photos of its subfolders">
            <input type="checkbox" checked={recursive} onChange={(e) => setParam('sub', e.target.checked)} />
            Subfolders
          </label>

          <button
            className={`btn ${current.favorite ? 'btn-warning' : 'btn-secondary'}`}
            onClick={toggleFavorite}
            title="Favorite, on every disk (F or *)"
          >
            <Star size={20} fill={current.favorite ? 'currentColor' : 'none'} />
          </button>

          <LoupeButton loupe={loupe} />

          <button
            className={`btn ${current.discarded ? 'btn-secondary' : 'btn-danger'}`}
            onClick={toggleDiscard}
            title={current.discarded
              ? 'Keep it (D)'
              : 'Discard: to the trash of every disk when the changes are applied (D or Del)'}
          >
            {current.discarded ? <Undo2 size={20} /> : <Trash2 size={20} />}
          </button>

          <button
            className="btn btn-secondary"
            onClick={() => navigate(archiveUrl('folder', volume, path, recursive))}
            title="All the photos as a grid: minimize the rest, and apply the changes on the disks"
          >
            <LayoutGrid size={20} />
            Grid
          </button>

          {done ? (
            <button className="btn btn-secondary" disabled={busy} onClick={() => markLookedAt(false)}>
              <Undo2 size={20} /> Not looked at
            </button>
          ) : (
            <button
              className="btn btn-success"
              disabled={busy}
              onClick={() => markLookedAt(true)}
              title="Its photos count as looked at in search of favorites, on every disk. Then the next folder."
            >
              <CheckCheck size={20} /> Looked at: next folder
            </button>
          )}
        </div>
      </div>

      {favoritesOnly && (
        <div className="gallery-filter-bar">
          <Star size={16} fill="currentColor" />
          <span>Showing {photos.length} favorite photos</span>
          <button className="btn btn-secondary" onClick={() => setParam('favorites', false)} title="Show all photos">
            <X size={16} />
            Show all
          </button>
        </div>
      )}

      <div className="gallery-content">
        <PhotoViewer
          photo={current}
          src={fullSize}
          fallbackSrc={catalogImages.thumb(current.sha256)}
          video={current.is_video && connected}
          versionLabel={connected
            ? `Original, from «${volume}»`
            : connected === null ? 'Thumbnail' : `Thumbnail: connect «${volume}» to see it full size`}
          discarded={current.discarded}
          details={(
            <>
              <span className="photo-meta" title={current.rel_path}>Folder: {folderOf(current.rel_path) || '/'}</span>
              {marks.length > 0 && <span className="photo-meta">{marks.join(' · ')}</span>}
            </>
          )}
          isShowingWebVersion={false}
          onPrevious={() => move(-1)}
          onNext={() => move(1)}
          deleteNotice={notice}
          onUndoDelete={undoDiscard}
          onDismissDeleteNotice={() => setNotice(null)}
          loupeZoom={loupe.zoom}
          onLoupeWheel={loupe.changeZoom}
        />
      </div>

      <ThumbnailStrip
        photos={photos}
        currentIndex={viewIndex}
        selectedIds={selectedIds}
        stripWindow={stripWindow}
        onSelect={setCurrentIndex}
        onToggleSelection={toggleSelection}
        thumbSrc={(photo) => catalogImages.thumb(photo.sha256)}
      />

      <Timeline
        photos={photos}
        currentIndex={viewIndex}
        sortMode={sortMode}
        onSortChange={handleSortChange}
        windowStart={stripWindow.start}
        windowSize={stripWindow.pageSize}
        onSeek={setCurrentIndex}
        thumbSrc={(photo) => catalogImages.thumb(photo.sha256)}
      />

      <BatchActionBar
        selectedIds={Array.from(selectedIds)}
        total={photos.length}
        onFavorite={batchFavorite}
        onDelete={batchDiscard}
        onClear={() => setSelectedIds(new Set())}
        isLoading={busy}
        deleteLabel="Discard"
        deleteTitle="Discard: to the trash of every disk when the changes are applied"
      />
    </div>
  );
}

// The similar photos of an archive folder, reviewed with the screen of Find Duplicates.
// "Discard" marks them in the catalog (to the trash of every disk when the changes are applied).
function archiveSource(volume, path, recursive, connected) {
  const toCard = (file) => ({
    id: file.rel_path,
    asset_id: file.asset_id,
    sha256: file.sha256,
    rel_path: file.rel_path,
    filename: basename(file.rel_path),
    filepath: file.rel_path,
    width: file.width,
    height: file.height,
    size: file.size,
    date_taken: file.date_taken,
    is_whatsapp: file.is_whatsapp,
    has_exif: file.has_exif,
    camera_model: file.camera_model,
    gps_latitude: file.gps_latitude,
    is_favorite: file.favorite,
    has_web: false,
  });
  const assetIds = (photos) => [...new Set(photos.map((photo) => photo.asset_id))];

  return {
    backPath: archiveUrl('review', volume, path, recursive),
    webVersions: false,
    labels: {
      title: 'Similar photos',
      delete: 'Discard',
      deleted: 'Discarded',
      back: 'Back to the photos',
      emptyText: 'No similar photos left here: photos taken one after another that look alike show up in this screen.',
    },
    imageSrc: (photo) => (connected ? catalogImages.original(volume, photo.rel_path) : catalogImages.thumb(photo.sha256)),
    fallbackSrc: (photo) => catalogImages.thumb(photo.sha256),

    loadGroups: async () => {
      const response = await catalogAPI.folderFiles(volume, path, recursive);
      return similarGroups(response.data.files, readSimilarReviewed())
        .map((group) => ({ id: group.id, photos: group.files.map(toCard) }));
    },
    deletePhotos: async (photos) => {
      try {
        await catalogAPI.discard(assetIds(photos), true);
        return { failedIds: [], error: null };
      } catch (error) {
        return { failedIds: photos.map((photo) => photo.id), error };
      }
    },
    markReviewed: async (group) => addSimilarReviewed(assetIds(group.photos)),
    onPageHide: (photos, groupId) => {
      catalogAPI.discardOnPageHide(assetIds(photos));
      addSimilarReviewed(groupId.split('-').map(Number));
    },
  };
}

export function ArchiveSimilar() {
  const { volume, path, recursive } = useFolderParams();
  const connected = useConnected(volume);
  const source = useMemo(
    () => archiveSource(volume, path, recursive, Boolean(connected)),
    [volume, path, recursive, connected],
  );
  // A new source reloads the groups: wait to know where the pictures come from
  if (connected === null) {
    return (
      <div className="gallery-loading">
        <div className="spinner"></div>
      </div>
    );
  }
  return <DuplicateReview source={source} />;
}

export default ArchiveReview;
