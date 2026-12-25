import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  Bookmark,
  FileImage,
  FlipHorizontal2,
  Film,
  HardDriveUpload,
  Loader,
  Map as MapIcon,
  MapPin,
  Monitor,
  RotateCw,
  Search,
  Star,
  Trash2,
  X
} from 'lucide-react';
import { apiErrorMessage, foldersAPI, photosAPI } from '../services/api';
import BatchActionBar from '../components/BatchActionBar';
import NewPhotosNotice from '../components/NewPhotosNotice';
import ProjectBackupDialog from '../components/ProjectBackupDialog';
import { LoupeButton } from '../components/Loupe';
import PhotoViewer from '../components/PhotoViewer';
import ProgressBar from '../components/ProgressBar';
import ThumbnailStrip from '../components/ThumbnailStrip';
import Timeline from '../components/Timeline';
import { useToast } from '../components/Toast';
import useBackgroundTask from '../hooks/useBackgroundTask';
import useLoupe from '../hooks/useLoupe';
import useStripWindow from '../hooks/useStripWindow';
import { NEARBY_RADII_KM, readPositionFilter, toQueryString } from '../utils/geo';
import { readReviewPosition, saveReviewPosition } from '../utils/reviewPosition';
import './Gallery.css';

const PAGE_SIZE = 2000;
const WEB_MODE = 'web';
const SORT_STORAGE_KEY = 'gallery.sort';
// Task states of the backend, as shown next to the photo counter
const TASK_STATUS = {
  pending: 'en espera',
  running: 'en marcha',
  completed: 'terminada',
  failed: 'fallida',
  cancelled: 'cancelada',
};

function storedSort() {
  try {
    return localStorage.getItem(SORT_STORAGE_KEY) === 'date' ? 'date' : 'name';
  } catch {
    return 'name';
  }
}

function Gallery() {
  const { folderId } = useParams();
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();

  // Optional position filter (from the map or "Nearby photos") and photo to open (?photo=ID)
  const positionFilter = readPositionFilter(searchParams);
  const favoritesOnly = searchParams.get('favorites') === '1';
  // ?sort= wins; otherwise the last order chosen in this browser
  const urlSort = searchParams.get('sort');
  const sortMode = urlSort === 'date' || urlSort === 'name' ? urlSort : storedSort();
  const filterQuery = toQueryString({
    ...(positionFilter?.params || {}),
    only_favorites: favoritesOnly ? 'true' : null,
    sort: sortMode === 'date' ? 'date' : null
  });
  const focusId = Number(searchParams.get('photo')) || null;
  // The folder + filter/sort a loaded list belongs to
  const listKey = `${folderId}|${filterQuery}`;
  // "Where I left off" is only kept for the whole folder, not for a filtered view
  const tracksPosition = !positionFilter && !favoritesOnly;

  const [photos, setPhotos] = useState([]);
  const [currentIndex, setCurrentIndex] = useState(0);
  // listKey of the list on screen (?photo= must not be looked up in the previous list),
  // and of the last list loaded to the end
  const [loadedKey, setLoadedKey] = useState(null);
  const [completeKey, setCompleteKey] = useState(null);
  // listKey whose starting photo was decided (resumed or not): the position is saved after that
  const [resumedKey, setResumedKey] = useState(null);
  const [resumeNotice, setResumeNotice] = useState(null);
  const loupe = useLoupe();
  const [loading, setLoading] = useState(true);
  const [folderStats, setFolderStats] = useState(null);
  const [showWebVersion, setShowWebVersion] = useState(true);
  const [selectedIds, setSelectedIds] = useState(new Set());
  const [batchLoading, setBatchLoading] = useState(false);
  const [rotationLoading, setRotationLoading] = useState(false);
  const [taskKind, setTaskKind] = useState(null);
  const [imageRevision, setImageRevision] = useState(0);
  const [deleteNotice, setDeleteNotice] = useState(null);
  const [photoDetails, setPhotoDetails] = useState(null);
  const [sendingToBackups, setSendingToBackups] = useState(false);
  const loadRequestRef = useRef(0);
  const appliedFocusRef = useRef(null);
  // Photos removed from the list while a load is in flight: the load must not bring them back
  const removedDuringLoadRef = useRef(new Set());
  const transformInFlightRef = useRef(false);
  // Photo on screen: a reload may find it at another position (new photos before it)
  const currentIdRef = useRef(null);

  const {
    taskId,
    setTaskId,
    status: backgroundStatus,
    progress: backgroundProgress,
    isRunning: backgroundTaskRunning,
    error: backgroundTaskError,
    result: backgroundTaskResult
  } = useBackgroundTask();

  // currentIndex is clamped by an effect, i.e. after the render where the list shrank:
  // rendering uses a clamped copy so that render never reads past the end
  const viewIndex = Math.min(currentIndex, Math.max(0, photos.length - 1));
  const stripWindow = useStripWindow(viewIndex, photos.length);

  const generatingThumbs = backgroundTaskRunning && taskKind === 'thumbs';
  const generatingWeb = backgroundTaskRunning && taskKind === 'web';
  // The list only has summaries; metadata and web version details come from /get for the current photo
  const currentSummary = photos[viewIndex];
  useEffect(() => {
    currentIdRef.current = currentSummary?.id ?? null;
  }, [currentSummary?.id]);
  const currentPhoto = currentSummary && photoDetails?.id === currentSummary.id
    ? { ...photoDetails, ...currentSummary }
    : currentSummary;
  const isShowingWebVersion = Boolean(currentPhoto?.has_web && showWebVersion);
  const mainPhotoSrc = currentPhoto
    ? `${photosAPI.getFile(currentPhoto.id, false, isShowingWebVersion, currentPhoto.phash)}&rev=${imageRevision}`
    : '';

  // Loads every page of the folder. `progressive` shows each page as it arrives (first load);
  // reloads swap the list only once complete so the current position is kept.
  const loadPhotos = useCallback(async ({ progressive = false } = {}) => {
    const requestId = ++loadRequestRef.current;
    const key = `${folderId}|${filterQuery}`;
    setCompleteKey(null);
    removedDuringLoadRef.current = new Set();
    const withoutRemoved = (list) => list.filter((photo) => !removedDuringLoadRef.current.has(photo.id));
    try {
      setLoading(true);
      let loaded = [];
      let total = null;
      const filterParams = Object.fromEntries(new URLSearchParams(filterQuery));

      while (total === null || loaded.length < total) {
        const response = await photosAPI.list(folderId, { ...filterParams, skip: loaded.length, limit: PAGE_SIZE });
        if (requestId !== loadRequestRef.current) {
          return; // a newer load has started
        }

        const page = response.data.photos || [];
        total = response.data.total;
        loaded = loaded.concat(page);

        if (progressive) {
          setPhotos(withoutRemoved(loaded));
          setLoadedKey(key);
          setLoading(false);
        }
        if (page.length === 0) {
          break;
        }
      }

      if (removedDuringLoadRef.current.size > 0) {
        // Pages are fetched by offset: a removal shifted the later pages, so a photo
        // may have been skipped. Load again (the list is replaced once complete).
        loadPhotos();
        return;
      }
      setPhotos(loaded);
      setLoadedKey(key);
      if (!progressive) {
        const index = loaded.findIndex((photo) => photo.id === currentIdRef.current);
        if (index >= 0) {
          setCurrentIndex(index);
        }
      }
      const loadedIds = new Set(loaded.map((photo) => photo.id));
      setSelectedIds((prev) => new Set([...prev].filter((id) => loadedIds.has(id))));
    } catch (error) {
      console.error('Error al cargar las fotos:', error);
      toast.error(apiErrorMessage(error, 'No se han podido cargar las fotos'));
    } finally {
      if (requestId === loadRequestRef.current) {
        setLoading(false);
        setCompleteKey(key); // also after an error: nothing more is coming
      }
    }
  }, [folderId, filterQuery, toast]);

  // Removes photos from the list (functional update: concurrent actions don't undo each other)
  const removeFromList = useCallback((ids) => {
    const removed = new Set(ids);
    removed.forEach((id) => removedDuringLoadRef.current.add(id));
    setPhotos((prev) => prev.filter((photo) => !removed.has(photo.id)));
    setSelectedIds((prev) => new Set([...prev].filter((id) => !removed.has(id))));
  }, []);

  // Keep the position valid whenever the list shrinks
  useEffect(() => {
    setCurrentIndex((prev) => Math.min(prev, Math.max(0, photos.length - 1)));
  }, [photos.length]);

  const loadFolderStats = useCallback(async () => {
    try {
      const response = await foldersAPI.getStats(folderId);
      setFolderStats(response.data);
    } catch (error) {
      console.error('Error al cargar los datos de la carpeta:', error);
    }
  }, [folderId]);

  useEffect(() => {
    setCurrentIndex(0); // a different folder or filter is a different list
    setSelectedIds(new Set());
    setResumeNotice(null);
    loadPhotos({ progressive: true });
    loadFolderStats();
  }, [loadPhotos, loadFolderStats]);

  // Jump to ?photo=ID once it has been loaded
  useEffect(() => {
    const focusKey = `${listKey}|${focusId}`;
    if (!focusId || appliedFocusRef.current === focusKey || loadedKey !== listKey) {
      return;
    }
    const index = photos.findIndex((photo) => photo.id === focusId);
    if (index >= 0) {
      setCurrentIndex(index);
      appliedFocusRef.current = focusKey;
    }
  }, [photos, focusId, listKey, loadedKey]);

  // Opening the whole folder again goes back to the photo where the last visit left off.
  // ?photo= wins. If that photo is gone, the same position in the list is used.
  useEffect(() => {
    if (resumedKey === listKey || loadedKey !== listKey) {
      return;
    }
    const saved = tracksPosition && !focusId ? readReviewPosition(folderId) : null;
    if (!saved) {
      setResumedKey(listKey);
      return;
    }
    let index = photos.findIndex((photo) => photo.id === saved.id);
    if (index < 0) {
      if (completeKey !== listKey) {
        return; // it may be in a page still loading
      }
      index = Math.min(saved.index, photos.length - 1);
    }
    // Same render as the jump: the position is not saved while still on the first photo
    setResumedKey(listKey);
    if (index > 0) {
      setCurrentIndex(index);
      setResumeNotice({ photoId: photos[index].id });
    }
  }, [photos, listKey, loadedKey, completeKey, resumedKey, tracksPosition, focusId, folderId]);

  // Remember the photo on screen as "where I left off"
  useEffect(() => {
    if (!tracksPosition || resumedKey !== listKey || loadedKey !== listKey || !currentSummary) {
      return;
    }
    saveReviewPosition(folderId, { id: currentSummary.id, index: viewIndex, total: photos.length });
  }, [currentSummary, viewIndex, photos.length, tracksPosition, resumedKey, listKey, loadedKey, folderId]);

  // The "resumed here" notice goes away once you move on
  useEffect(() => {
    if (resumeNotice && currentSummary && currentSummary.id !== resumeNotice.photoId) {
      setResumeNotice(null);
    }
  }, [resumeNotice, currentSummary]);

  const handleStartOver = () => {
    setCurrentIndex(0);
    setResumeNotice(null);
  };

  useEffect(() => {
    if (!currentSummary?.id) {
      setPhotoDetails(null);
      return undefined;
    }

    let cancelled = false;
    photosAPI.get(currentSummary.id)
      .then((response) => {
        if (!cancelled) {
          setPhotoDetails(response.data);
        }
      })
      .catch((error) => console.error('Error al cargar los datos de la foto:', error));

    return () => {
      cancelled = true;
    };
  }, [currentSummary?.id, imageRevision]);

  // Each task result is handled once, not again whenever the filter (and so loadPhotos) changes
  const handledResultRef = useRef(null);
  useEffect(() => {
    if (!backgroundTaskResult || handledResultRef.current === backgroundTaskResult) {
      return;
    }
    handledResultRef.current = backgroundTaskResult;

    loadPhotos();
    loadFolderStats();
    setTaskKind(null);
  }, [backgroundTaskResult, loadPhotos, loadFolderStats]);

  useEffect(() => {
    if (!backgroundTaskError) {
      return;
    }

    toast.error(`Ha fallado la tarea en segundo plano: ${backgroundTaskError}`);
    setTaskKind(null);
  }, [backgroundTaskError, toast]);

  const startGeneration = async (kind, request, errorMessage) => {
    try {
      const response = await request();
      if (!response.data.task_id) {
        toast.info(response.data.message);
        loadPhotos();
        loadFolderStats();
        return;
      }
      setTaskKind(kind);
      setTaskId(response.data.task_id);
    } catch (error) {
      console.error(errorMessage, error);
      toast.error(apiErrorMessage(error, errorMessage));
    }
  };

  // Photos added by the notice's scan: shown now, and again once their dates are known
  const handleRescanned = (scan) => {
    loadPhotos();
    loadFolderStats();
    if (scan.analysis_task_id && !backgroundTaskRunning) {
      setTaskKind('analysis');
      setTaskId(scan.analysis_task_id);
    }
  };

  const handleGenerateWeb = () => startGeneration(
    'web', () => photosAPI.generateWebAsync(folderId, WEB_MODE), 'No se han podido generar las versiones web'
  );

  const handleGenerateThumbs = () => startGeneration(
    'thumbs', () => photosAPI.generateThumbsAsync(folderId), 'No se han podido generar las miniaturas'
  );

  const handleToggleSelection = (photoId) => {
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

  const handleClearSelection = () => {
    setSelectedIds(new Set());
  };

  // A batch answers 200 even when some photos failed: report it and only apply the rest
  const splitBatchResult = (data, ids) => {
    const failed = new Set(data.failed_ids || []);
    const succeeded = new Set([...ids].filter((id) => !failed.has(id)));
    if (failed.size > 0) {
      toast.error(data.message);
    } else {
      toast.success(data.message);
    }
    return { failed, succeeded };
  };

  const handleBatchFavorite = async () => {
    if (selectedIds.size === 0) {
      return;
    }

    try {
      setBatchLoading(true);
      const response = await photosAPI.batchOperation('favorite', Array.from(selectedIds));
      const { failed, succeeded } = splitBatchResult(response.data, selectedIds);
      setPhotos((prev) => prev.map((photo) => (
        succeeded.has(photo.id) ? { ...photo, is_favorite: true } : photo
      )));
      setSelectedIds(failed); // failed photos stay selected so they can be retried
    } catch (error) {
      console.error('Error al marcar favoritas por lotes:', error);
      toast.error(apiErrorMessage(error, 'No se han podido marcar las favoritas'));
    } finally {
      setBatchLoading(false);
    }
  };

  const handleBatchDelete = async () => {
    if (selectedIds.size === 0) {
      return;
    }

    if (!window.confirm(`¿Mover ${selectedIds.size} fotos a cancellate?`)) {
      return;
    }

    try {
      setBatchLoading(true);
      const response = await photosAPI.batchOperation('delete', Array.from(selectedIds));
      const { succeeded } = splitBatchResult(response.data, selectedIds);
      removeFromList(succeeded); // failed photos stay listed and selected
      loadFolderStats();
    } catch (error) {
      console.error('Error al borrar por lotes:', error);
      toast.error(apiErrorMessage(error, 'No se han podido borrar las fotos'));
    } finally {
      setBatchLoading(false);
    }
  };

  const handlePrevious = () => {
    setCurrentIndex((prev) => (prev > 0 ? prev - 1 : photos.length - 1));
  };

  const handleNext = () => {
    setCurrentIndex((prev) => (prev < photos.length - 1 ? prev + 1 : 0));
  };

  // Jump by one page of thumbnails (PageUp/PageDown)
  const handleJumpPage = (direction) => {
    setCurrentIndex((prev) => Math.max(0, Math.min(photos.length - 1, prev + direction * stripWindow.pageSize)));
  };

  const handleSortChange = (mode) => {
    if (mode === sortMode) {
      return;
    }
    try {
      localStorage.setItem(SORT_STORAGE_KEY, mode);
    } catch {
      // private mode: the order still applies through the URL
    }
    // Keep the photo on screen after reordering
    const next = new URLSearchParams(searchParams);
    next.set('sort', mode);
    if (currentPhoto) {
      next.set('photo', currentPhoto.id);
    }
    setSearchParams(next, { replace: true });
  };

  const handleToggleFavorite = async () => {
    try {
      const photo = photos[currentIndex];
      const response = await photosAPI.toggleFavorite(photo.id);
      if (favoritesOnly && !response.data.is_favorite) {
        removeFromList([photo.id]); // no longer matches the "favorites only" view
        return;
      }
      setPhotos((prev) => prev.map((item) => (
        item.id === photo.id ? { ...item, is_favorite: response.data.is_favorite } : item
      )));
    } catch (error) {
      console.error('Error al cambiar la favorita:', error);
      toast.error(apiErrorMessage(error, 'No se ha podido cambiar la favorita'));
    }
  };

  const handleDelete = async () => {
    try {
      const photo = photos[currentIndex];
      await photosAPI.delete(photo.id);
      removeFromList([photo.id]);
      setDeleteNotice({
        photoId: photo.id,
        filename: photo.filename
      });
      loadFolderStats();
    } catch (error) {
      console.error('Error al borrar la foto:', error);
      toast.error(apiErrorMessage(error, 'No se ha podido borrar la foto'));
    }
  };

  const handleUndoDelete = async () => {
    if (!deleteNotice) {
      return;
    }

    try {
      await photosAPI.restore(deleteNotice.photoId);
      setDeleteNotice(null);
      await loadPhotos();
      await loadFolderStats();
    } catch (error) {
      console.error('Error al recuperar la foto:', error);
      toast.error(apiErrorMessage(error, 'No se ha podido recuperar la foto'));
    }
  };

  const transformCurrentPhoto = async (request, errorMessage) => {
    // One at a time: two concurrent rotations of the same file could lose one of them
    if (transformInFlightRef.current) {
      return;
    }
    transformInFlightRef.current = true;
    try {
      setRotationLoading(true);
      const photo = photos[currentIndex];
      await request(photo.id);
      const response = await photosAPI.get(photo.id);
      setPhotos((prev) => prev.map((item) => (item.id === photo.id ? response.data : item)));
      setImageRevision((prev) => prev + 1);
    } catch (error) {
      console.error(errorMessage, error);
      toast.error(apiErrorMessage(error, errorMessage));
    } finally {
      transformInFlightRef.current = false;
      setRotationLoading(false);
    }
  };

  const handleRotate = (degrees = 90) => transformCurrentPhoto(
    (photoId) => photosAPI.rotate(photoId, degrees), 'No se ha podido girar la foto'
  );

  const handleFlip = (direction = 'horizontal') => transformCurrentPhoto(
    (photoId) => photosAPI.flip(photoId, direction), 'No se ha podido voltear la foto'
  );

  const handleToggleImageVersion = () => {
    setShowWebVersion((prev) => !prev);
  };

  const hasLocation = currentPhoto?.gps_latitude != null && currentPhoto?.gps_longitude != null;

  const handleShowOnMap = () => {
    navigate(hasLocation ? `/map/${folderId}?focus=${currentPhoto.id}` : `/map/${folderId}`);
  };

  const showNearby = (latitude, longitude, radiusKm, photoId) => {
    navigate(`/gallery/${folderId}?${toQueryString({
      near_lat: latitude,
      near_lon: longitude,
      radius_km: radiusKm,
      photo: photoId,
      favorites: favoritesOnly ? 1 : null,
      sort: urlSort
    })}`);
  };

  const handleShowNearby = () => {
    if (hasLocation) {
      showNearby(currentPhoto.gps_latitude, currentPhoto.gps_longitude, 1, currentPhoto.id);
    }
  };

  const handleToggleFavoritesOnly = () => {
    const next = new URLSearchParams(searchParams);
    if (favoritesOnly) {
      next.delete('favorites');
    } else {
      next.set('favorites', '1');
    }
    setSearchParams(next);
  };

  const handleChangeRadius = (radiusKm) => {
    const { near_lat: latitude, near_lon: longitude } = positionFilter.params;
    showNearby(latitude, longitude, radiusKm, currentPhoto?.id);
  };

  // The listener is registered once and always calls the latest handlers
  const keyHandlersRef = useRef(null);
  // No shortcuts while the list is loading or empty: they would act on photos not on screen
  keyHandlersRef.current = loading || photos.length === 0 ? null : {
    ArrowRight: handleNext,
    ArrowLeft: handlePrevious,
    PageDown: () => handleJumpPage(1),
    PageUp: () => handleJumpPage(-1),
    Home: () => setCurrentIndex(0),
    End: () => setCurrentIndex(photos.length - 1),
    f: handleToggleFavorite,
    '*': handleToggleFavorite, // Shift++ on a Spanish keyboard, or the numeric keypad
    d: handleDelete,
    Delete: handleDelete,
    h: () => handleFlip('horizontal'),
    r: () => handleRotate(90),
    v: handleToggleImageVersion,
    m: handleShowOnMap,
    l: loupe.toggle,
    '+': () => loupe.changeZoom(1),
    '-': () => loupe.changeZoom(-1)
  };

  useEffect(() => {
    const handleKeyPress = (event) => {
      if (event.target.closest?.('input, textarea, select, [contenteditable="true"]')
          || document.querySelector('.keyboard-shortcuts-overlay, .dialog-backdrop')) {
        return;
      }
      // Ctrl+D, Ctrl+R, Ctrl+F... are browser shortcuts: they must not delete, rotate or favorite
      if (event.ctrlKey || event.altKey || event.metaKey) {
        return;
      }
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
      // Holding a key down must not delete or rotate photo after photo
      if (event.repeat && !['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown'].includes(key)) {
        return;
      }
      const handler = keyHandlersRef.current?.[key];
      if (handler) {
        if (key.startsWith('Page') || key === 'Home' || key === 'End') {
          event.preventDefault(); // they would also scroll the info panel
        }
        handler();
      }
    };

    window.addEventListener('keydown', handleKeyPress);
    return () => window.removeEventListener('keydown', handleKeyPress);
  }, []);

  if (loading) {
    return (
      <div className="gallery-loading">
        <div className="spinner"></div>
        <p>Cargando fotos…</p>
      </div>
    );
  }

  if (photos.length === 0) {
    return (
      <div className="gallery-empty">
        {deleteNotice && (
          // The viewer (and its Undo) is gone once the last photo was deleted
          <div className="gallery-empty-undo">
            <span>{deleteNotice.filename} movida a cancellate</span>
            <button className="btn btn-secondary" onClick={handleUndoDelete}>
              Deshacer
            </button>
          </div>
        )}
        <NewPhotosNotice
          folderId={folderId}
          className="gallery-filter-bar"
          onUpdated={handleRescanned}
        />
        <h2>No hay fotos</h2>
        {positionFilter || favoritesOnly ? (
          <>
            <p>
              {favoritesOnly && !positionFilter
                ? 'Todavía no hay favoritas: marca fotos con la estrella (F).'
                : 'Ninguna foto cumple este filtro.'}
            </p>
            <button className="btn btn-primary" onClick={() => navigate(`/gallery/${folderId}`)}>
              Ver todas las fotos
            </button>
          </>
        ) : (
          <>
            <p>Esta carpeta todavía no contiene ninguna foto.</p>
            <button className="btn btn-primary" onClick={() => navigate('/')}>
              Volver al inicio
            </button>
          </>
        )}
      </div>
    );
  }

  return (
    <div className="gallery-page">
      {sendingToBackups && (
        <ProjectBackupDialog
          folderId={Number(folderId)}
          name={folderStats?.name || 'este proyecto'}
          onClose={() => setSendingToBackups(false)}
        />
      )}
      <div className="gallery-header">
        <button className="btn btn-secondary" onClick={() => navigate('/')}>
          <ArrowLeft size={20} />
          Volver
        </button>

        <div className="gallery-info">
          <h2>{folderStats?.name || 'Galería'}</h2>
          <ProgressBar current={viewIndex + 1} total={photos.length} />
          {taskId && (
            <span>
              Tarea {TASK_STATUS[backgroundStatus] || 'en espera'} {backgroundTaskRunning ? `(${backgroundProgress}%)` : ''}
            </span>
          )}
        </div>

        <div className="gallery-actions">
          {!folderStats?.has_thumbs && (
            <button
              className="btn btn-primary"
              onClick={handleGenerateThumbs}
              disabled={generatingThumbs}
            >
              {generatingThumbs ? (
                <>
                  <Loader className="animate-spin" size={20} />
                  Generando…
                </>
              ) : (
                'Generar miniaturas'
              )}
            </button>
          )}

          <button
            className="btn btn-primary"
            onClick={() => navigate(`/compare/${folderId}`)}
            title="Buscar y quitar duplicados"
          >
            <Search size={20} />
            Buscar duplicados
          </button>

          <button
            className="btn btn-primary"
            onClick={handleShowOnMap}
            title="Mapa de fotos (M)"
          >
            <MapIcon size={20} />
            Mapa
          </button>

          <button
            className="btn btn-primary"
            onClick={() => navigate(`/videos/${folderId}`)}
            title="Reducir los vídeos pesados del proyecto antes de enviarlo a los backups"
          >
            <Film size={20} />
            Vídeos
          </button>

          <button
            className="btn btn-primary"
            onClick={() => setSendingToBackups(true)}
            title="Copiar este proyecto a los discos de backup"
          >
            <HardDriveUpload size={20} />
            Enviar a los backups
          </button>

          <button
            className={`btn btn-secondary ${favoritesOnly ? 'btn-filter-active' : ''}`}
            onClick={handleToggleFavoritesOnly}
            title={favoritesOnly ? 'Ver todas las fotos' : 'Ver solo las favoritas'}
          >
            <Star size={20} fill={favoritesOnly ? 'currentColor' : 'none'} />
            Favoritas
          </button>

          <button
            className={`btn ${currentPhoto.is_favorite ? 'btn-warning' : 'btn-secondary'}`}
            onClick={handleToggleFavorite}
            title="Favorita (F o *)"
          >
            <Star size={20} fill={currentPhoto.is_favorite ? 'currentColor' : 'none'} />
          </button>

          <LoupeButton loupe={loupe} />

          <button
            className="btn btn-secondary"
            onClick={() => handleRotate(90)}
            disabled={rotationLoading}
            title="Girar 90° (R)"
          >
            <RotateCw size={20} />
          </button>

          <button
            className="btn btn-secondary"
            onClick={() => handleFlip('horizontal')}
            disabled={rotationLoading}
            title="Voltear en horizontal (H)"
          >
            <FlipHorizontal2 size={20} />
          </button>

          <button
            className="btn btn-info"
            onClick={handleGenerateWeb}
            disabled={generatingWeb}
            title="Generar versiones web (las fotos de WhatsApp se saltan: ya están comprimidas)"
          >
            {generatingWeb ? <Loader size={20} className="spinning" /> : <Monitor size={20} />}
          </button>

          <button
            className="btn btn-info"
            onClick={handleGenerateThumbs}
            disabled={generatingThumbs}
            title="Generar miniaturas"
          >
            {generatingThumbs ? <Loader size={20} className="spinning" /> : <FileImage size={20} />}
          </button>

          <button
            className={`btn ${isShowingWebVersion ? 'btn-success' : 'btn-secondary'}`}
            onClick={handleToggleImageVersion}
            title={
              currentPhoto.has_web
                ? (isShowingWebVersion ? 'Ver el original (V)' : 'Ver la versión web (V)')
                : (currentPhoto.is_whatsapp
                  ? 'Foto de WhatsApp: ya está comprimida, no necesita versión web'
                  : 'No hay versión web')
            }
            disabled={!currentPhoto.has_web}
          >
            {isShowingWebVersion ? <Monitor size={20} /> : <FileImage size={20} />}
            {isShowingWebVersion ? 'Web' : 'Original'}
          </button>

          <button
            className="btn btn-danger"
            onClick={handleDelete}
            title="Borrar (D o Supr)"
          >
            <Trash2 size={20} />
          </button>
        </div>
      </div>

      <NewPhotosNotice
        folderId={folderId}
        className="gallery-filter-bar"
        onUpdated={handleRescanned}
      />

      {(positionFilter || favoritesOnly) && (
        <div className="gallery-filter-bar">
          {positionFilter ? <MapPin size={16} /> : <Star size={16} fill="currentColor" />}
          {!positionFilter && (
            <span>Se ven {photos.length} fotos favoritas</span>
          )}
          {positionFilter?.type === 'area' && (
            <span>Se ven {photos.length} fotos {favoritesOnly ? 'favoritas ' : ''}de la zona seleccionada en el mapa</span>
          )}
          {positionFilter?.type === 'near' && (
            <span>
              Se ven {photos.length} fotos {favoritesOnly ? 'favoritas ' : ''}a menos de{' '}
              <select
                value={positionFilter.params.radius_km}
                onChange={(event) => handleChangeRadius(Number(event.target.value))}
              >
                {[...new Set([...NEARBY_RADII_KM, positionFilter.params.radius_km])]
                  .sort((a, b) => a - b)
                  .map((radius) => (
                    <option key={radius} value={radius}>{radius} km</option>
                  ))}
              </select>
            </span>
          )}
          {positionFilter?.type === 'area' && (
            <button className="btn btn-secondary" onClick={() => navigate(`/map/${folderId}`)}>
              Volver al mapa
            </button>
          )}
          <button className="btn btn-secondary" onClick={() => navigate(`/gallery/${folderId}`)} title="Ver todas las fotos">
            <X size={16} />
            Ver todas
          </button>
        </div>
      )}

      {resumeNotice && (
        <div className="gallery-filter-bar gallery-resume-bar">
          <Bookmark size={16} />
          <span>
            Sigues por donde ibas: foto {viewIndex + 1} de {photos.length}
          </span>
          <button className="btn btn-secondary" onClick={handleStartOver} title="Ir a la primera foto (Inicio)">
            Empezar por la primera foto
          </button>
          <button className="btn btn-secondary" onClick={() => setResumeNotice(null)} title="Cerrar">
            <X size={16} />
          </button>
        </div>
      )}

      <div className="gallery-content">
        <PhotoViewer
          loupeZoom={loupe.zoom}
          onLoupeWheel={loupe.changeZoom}
          photo={currentPhoto}
          src={mainPhotoSrc}
          isShowingWebVersion={isShowingWebVersion}
          onPrevious={handlePrevious}
          onNext={handleNext}
          deleteNotice={deleteNotice}
          onUndoDelete={handleUndoDelete}
          onDismissDeleteNotice={() => setDeleteNotice(null)}
          onShowOnMap={handleShowOnMap}
          onShowNearby={handleShowNearby}
        />
      </div>

      <ThumbnailStrip
        photos={photos}
        currentIndex={viewIndex}
        selectedIds={selectedIds}
        stripWindow={stripWindow}
        onSelect={setCurrentIndex}
        onToggleSelection={handleToggleSelection}
      />

      <Timeline
        photos={photos}
        currentIndex={viewIndex}
        sortMode={sortMode}
        onSortChange={handleSortChange}
        windowStart={stripWindow.start}
        windowSize={stripWindow.pageSize}
        onSeek={setCurrentIndex}
      />

      <BatchActionBar
        selectedIds={Array.from(selectedIds)}
        total={photos.length}
        onFavorite={handleBatchFavorite}
        onDelete={handleBatchDelete}
        onClear={handleClearSelection}
        isLoading={batchLoading}
      />
    </div>
  );
}

export default Gallery;
