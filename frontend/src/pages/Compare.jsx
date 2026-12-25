import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  AlertTriangle, ArrowLeft, Camera, Check, ChevronLeft, ChevronRight, FileImage, Loader, Monitor, SkipForward, Star, Trash2, Undo2, ZoomIn
} from 'lucide-react';
import { apiErrorMessage, photosAPI, similarAPI } from '../services/api';
import LoupeLens, {
  clampLoupeZoomIndex, containedImageBox, DEFAULT_LOUPE_ZOOM_INDEX, LOUPE_ZOOM_LEVELS
} from '../components/Loupe';
import ProgressBar from '../components/ProgressBar';
import { useToast } from '../components/Toast';
import { formatFileSize } from '../utils/format';
import './Compare.css';

// How long a delete can be undone before the photos are actually moved to cancellate/
const UNDO_MS = 5000;
// Thumbnails of the deleted photos in the undo bar; the rest is summed up as "+N"
const UNDO_MAX_THUMBS = 6;
// The fewer photos deleted, the bigger their thumbnails
const undoThumbHeight = (count) => (count <= 2 ? 96 : count <= 4 ? 76 : 60);
// Flight of each deleted photo from its card to the undo bar
const FLIGHT_MS = 550;

// Must match the card CSS: the info line under the image, the gap between cards and the borders
const CARD_INFO_HEIGHT = 40;
const GRID_GAP = 12;
const CARD_BORDER = 6;

// Columns x rows that show the photos as large as possible in the available area
function chooseGrid(aspectRatios, width, height) {
  const count = aspectRatios.length;
  let best = { columns: Math.max(1, count), rows: 1, score: -1 };

  for (let columns = 1; columns <= count; columns += 1) {
    const rows = Math.ceil(count / columns);
    const cellWidth = (width - (columns - 1) * GRID_GAP) / columns - CARD_BORDER;
    const cellHeight = (height - (rows - 1) * GRID_GAP) / rows - CARD_INFO_HEIGHT - CARD_BORDER;
    if (cellWidth <= 0 || cellHeight <= 0) {
      continue;
    }

    // Visible area of each photo once fitted (object-fit: contain) into its cell
    const score = aspectRatios.reduce((total, ratio) => {
      const fittedWidth = Math.min(cellWidth, cellHeight * ratio);
      return total + fittedWidth * (fittedWidth / ratio);
    }, 0);

    if (score > best.score) {
      best = { columns, rows, score };
    }
  }

  return best;
}

// Copy of a card's picture, taken while it is still on screen and decoded: an <img> with the same
// URL would show black for a moment while the browser decodes the full photo again. The canvas is
// only shown, never read, so a cross-origin image is fine.
function snapshotImage(img) {
  if (!img || !img.complete || !img.naturalWidth || !img.naturalHeight) {
    return null;
  }
  try {
    const scale = Math.min(1, 1200 / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
    return canvas;
  } catch {
    return null;
  }
}

const pixelCount = (photo) => (photo.width && photo.height ? photo.width * photo.height : 0);

const aspectRatio = (photo) => (photo.width && photo.height ? photo.width / photo.height : 4 / 3);

const formatMegapixels = (pixels) => {
  const megapixels = pixels / 1e6;
  return `${megapixels.toFixed(megapixels < 10 ? 1 : 0)} MP`;
};

// Resolution compared with the largest photo of the group, so a downsized copy stands out
function describeResolution(photo, largestPixels, allSameSize) {
  const pixels = pixelCount(photo);
  if (!pixels || !largestPixels) {
    return { kind: 'unknown', label: 'Unknown size' };
  }

  const megapixels = formatMegapixels(pixels);
  if (allSameSize) {
    return { kind: 'same', label: megapixels };
  }

  const ratio = pixels / largestPixels;
  if (ratio >= 0.98) {
    return { kind: 'largest', label: `${megapixels} · Largest` };
  }

  const percent = Math.max(1, Math.round(ratio * 100));
  return {
    kind: ratio < 0.5 ? 'small' : 'smaller',
    label: `${megapixels} · ${percent}% of largest`
  };
}

// A copy without what the camera wrote (WhatsApp compresses the photo and removes its EXIF).
// A photo that keeps its EXIF is an original, even inside a WhatsApp folder.
function detectMessagingCopy(photo, resolution) {
  if (photo.has_exif) {
    return null;
  }
  if (photo.is_whatsapp) {
    return {
      label: 'WhatsApp · no EXIF',
      title: 'Sent or received by WhatsApp: compressed, and without camera, exact time or GPS'
    };
  }

  const longSide = Math.max(photo.width || 0, photo.height || 0);
  if (resolution.kind === 'small' && longSide > 0 && longSide <= 1600) {
    return {
      label: 'WhatsApp? · no EXIF',
      title: 'Small and without EXIF: probably a copy sent through WhatsApp or another messenger'
    };
  }

  return null;
}

// Card numbers as keys: "1", "1, 3"
const cardKeys = (cards) => cards.map(({ photo, number }, index) => (
  <span key={photo.id}>{index > 0 && ', '}<kbd>{number}</kbd></span>
));

// Above the photos when the group mixes originals and WhatsApp copies: which is which, and a
// warning while the selection has only copies ("Keep selected" would then delete the originals)
function OriginalsNotice({ originals, copies, onlyCopiesSelected, deleteLabel }) {
  const kept = ['date'];
  if (originals.some(({ photo }) => photo.camera_model)) {
    kept.push('camera');
  }
  if (originals.some(({ photo }) => photo.gps_latitude != null)) {
    kept.push('GPS');
  }
  return (
    <div className={`originals-notice ${onlyCopiesSelected ? 'is-warning' : ''}`} role="status">
      <AlertTriangle size={18} />
      <span>
        {cardKeys(originals)} <strong>original</strong> with EXIF ({kept.join(', ')})
        {' · '}
        {cardKeys(copies)} <strong>WhatsApp copy</strong>, compressed and without EXIF
      </span>
      {onlyCopiesSelected && (
        <strong>
          Only the copy is selected: <kbd>0</kbd> would {deleteLabel.toLowerCase()} the original
        </strong>
      )}
    </div>
  );
}

// Where the groups come from and what deleting does. A project folder: groups of similar photos
// of the PC, deleting moves them to cancellate/. The archive review passes its own source.
//   loadGroups(isCancelled, onProgress) -> groups [{ id, photos }]
//   deletePhotos(photos) -> ids of the photos that could not be deleted (and the first error)
//   markReviewed(group), onPageHide(photos, groupId): the group is done; the tab is closing
//   imageSrc(photo, web), fallbackSrc(photo): the picture, and what to show if it cannot be shown
export function projectSource(folderId) {
  return {
    backPath: `/gallery/${folderId}`,
    webVersions: true,
    labels: {
      title: 'Find and Remove Duplicates',
      delete: 'Delete',
      deleted: 'Deleted',
      back: 'Back to Gallery',
      emptyText: 'All photos in this folder appear to be unique!',
    },
    imageSrc: (photo, web) => photosAPI.getFile(photo.id, false, web, photo.phash),
    fallbackSrc: null,

    loadGroups: async (isCancelled, onProgress) => {
      const fetchPendingGroups = async () => {
        const groupsResponse = await similarAPI.getGroups(folderId, true);
        const detailResponses = await Promise.all(
          (groupsResponse.data.groups || []).map((group) => similarAPI.getGroup(group.id))
        );
        // Photos deleted from the gallery since grouping are no longer candidates
        return detailResponses
          .map((response) => ({
            ...response.data,
            photos: response.data.photos.filter((photo) => !photo.is_deleted)
          }))
          .filter((group) => group.photos.length > 1);
      };

      // Grouping only sees photos with hashes, so wait for any pending analysis first
      const waitForAnalysis = async () => {
        const response = await similarAPI.analyze(folderId);
        const { task_id: taskId } = response.data;
        if (!taskId) {
          return;
        }

        for (;;) {
          const { data: task } = await photosAPI.getTaskStatus(taskId);
          if (isCancelled()) {
            return;
          }
          onProgress(task.progress);
          if (['completed', 'failed', 'cancelled'].includes(task.status)) {
            return;
          }
          await new Promise((resolve) => setTimeout(resolve, 1000));
        }
      };

      let groups = await fetchPendingGroups();
      if (isCancelled() || groups.length > 0) {
        return groups;
      }
      await waitForAnalysis();
      if (isCancelled()) {
        return groups;
      }
      await similarAPI.group(folderId);
      groups = await fetchPendingGroups();
      return groups;
    },

    deletePhotos: async (photos) => {
      const results = await Promise.allSettled(photos.map((photo) => photosAPI.delete(photo.id)));
      const failed = photos.filter((_, index) => results[index].status === 'rejected').map((photo) => photo.id);
      return { failedIds: failed, error: results.find((result) => result.status === 'rejected')?.reason };
    },
    markReviewed: (group) => similarAPI.skipGroup(group.id),
    onPageHide: (photos, groupId) => {
      photos.forEach((photo) => photosAPI.deleteOnPageHide(photo.id));
      similarAPI.skipGroupOnPageHide(groupId);
    },
  };
}

function Compare() {
  const { folderId } = useParams();
  const source = useMemo(() => projectSource(folderId), [folderId]);
  return <DuplicateReview source={source} />;
}

export function DuplicateReview({ source }) {
  const navigate = useNavigate();
  const toast = useToast();
  const { labels } = source;

  const [groups, setGroups] = useState([]);
  // Photos whose picture could not be shown: their fallback is on screen
  const [fallbackIds, setFallbackIds] = useState(() => new Set());
  // groups.length means "past the last group": the done screen
  const [currentGroupIdx, setCurrentGroupIdx] = useState(0);
  const [loading, setLoading] = useState(true);
  const [selectedPhotos, setSelectedPhotos] = useState([]);
  const [photoVersions, setPhotoVersions] = useState({});
  const [analysisProgress, setAnalysisProgress] = useState(null);
  const [areaSize, setAreaSize] = useState({ width: 0, height: 0 });
  const [contentNode, setContentNode] = useState(null);

  // Loupe: the pointer position as a fraction of the hovered photo (u, v) and the box of every
  // photo, measured on each move so the render does not touch the DOM
  const [loupeOn, setLoupeOn] = useState(false);
  const [zoomIndex, setZoomIndex] = useState(DEFAULT_LOUPE_ZOOM_INDEX);
  const [loupe, setLoupe] = useState(null);
  const imageRefs = useRef(new Map());

  // The delete that can still be undone. The ref is the source of truth (timers and the
  // unmount cleanup read it); the state only drives the undo bar.
  const pendingRef = useRef(null);
  const pendingSeqRef = useRef(0);
  const [pending, setPending] = useState(null);
  const undoThumbRefs = useRef(new Map());

  // FLIP: each thumbnail is drawn in its final place in the undo bar, then animated from where
  // its photo was on screen, shrinking on the way
  useLayoutEffect(() => {
    if (!pending || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      return;
    }
    pending.photos.forEach((photo) => {
      const node = undoThumbRefs.current.get(photo.id);
      if (!node || !photo.from || !node.animate) {
        return;
      }
      const to = node.getBoundingClientRect();
      if (!to.width || !to.height) {
        return;
      }
      const dx = photo.from.left - to.left;
      const dy = photo.from.top - to.top;
      const scaleX = photo.from.width / to.width;
      const scaleY = photo.from.height / to.height;
      node.animate(
        [
          { transform: `translate(${dx}px, ${dy}px) scale(${scaleX}, ${scaleY}) rotate(0deg)`, opacity: 1 },
          { transform: `translate(${dx * 0.35}px, ${dy * 0.55}px) scale(${scaleX * 0.45}, ${scaleY * 0.45}) rotate(-4deg)`, opacity: 1, offset: 0.55 },
          { transform: 'none', opacity: 1 }
        ],
        { duration: FLIGHT_MS, easing: 'cubic-bezier(0.45, 0, 0.2, 1)' }
      );
    });
  }, [pending]);

  // `isCancelled` stops a load whose page was left (or that StrictMode discarded): two loads
  // regrouping at once would each delete the other's groups
  const loadGroups = useCallback(async (isCancelled = () => false) => {
    try {
      setLoading(true);
      const nextGroups = await source.loadGroups(isCancelled, setAnalysisProgress);
      if (isCancelled()) {
        return;
      }
      setGroups(nextGroups);
      setCurrentGroupIdx(0);
      setSelectedPhotos([]);
      setPhotoVersions({});
    } catch (error) {
      if (isCancelled()) {
        return;
      }
      console.error('Error loading groups:', error);
      toast.error(apiErrorMessage(error, 'Error loading similar photos'));
    } finally {
      if (!isCancelled()) {
        setLoading(false);
        setAnalysisProgress(null);
      }
    }
  }, [source, toast]);

  useEffect(() => {
    let cancelled = false;
    loadGroups(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [loadGroups]);

  // Carries out the pending delete now (undo window over, another delete, or leaving the page)
  const commitPending = useCallback(async () => {
    const action = pendingRef.current;
    if (!action) {
      return;
    }
    clearTimeout(action.timer);
    pendingRef.current = null;
    setPending(null);

    const deleted = action.groupPhotos.filter((photo) => action.photoIds.includes(photo.id));
    let failedIds;
    let firstError;
    try {
      ({ failedIds, error: firstError } = await source.deletePhotos(deleted));
    } catch (error) {
      failedIds = action.photoIds;
      firstError = error;
    }

    if (failedIds.length > 0) {
      // Put the photos that could not be moved back on screen; the group stays unreviewed
      setGroups((prev) => prev.map((group) => (
        group.id === action.groupId
          ? {
            ...group,
            photos: action.groupPhotos.filter((photo) => (
              failedIds.includes(photo.id) || group.photos.some((item) => item.id === photo.id)
            ))
          }
          : group
      )));
      console.error('Error deleting photos:', firstError);
      toast.error(apiErrorMessage(firstError, `Could not ${labels.delete.toLowerCase()} ${failedIds.length} photo(s)`));
      return;
    }

    try {
      await source.markReviewed({ id: action.groupId, photos: action.groupPhotos });
    } catch (error) {
      console.error('Error marking group as reviewed:', error);
      toast.error(apiErrorMessage(error, 'Error marking group as reviewed'));
    }
  }, [source, labels, toast]);

  const undoPending = () => {
    const action = pendingRef.current;
    if (!action) {
      return;
    }
    clearTimeout(action.timer);
    pendingRef.current = null;
    setPending(null);

    setGroups((prev) => prev.map((group) => (
      group.id === action.groupId ? { ...group, photos: action.groupPhotos } : group
    )));
    setCurrentGroupIdx(action.groupIdx);
    setSelectedPhotos(action.selection);
  };

  // Leaving the page within the undo window still deletes, as the user asked
  useEffect(() => () => {
    commitPending();
  }, [commitPending]);

  // Closing or reloading the tab: axios requests would be cancelled, keepalive ones are not
  useEffect(() => {
    const handlePageHide = () => {
      const action = pendingRef.current;
      if (!action) {
        return;
      }
      clearTimeout(action.timer);
      pendingRef.current = null;
      source.onPageHide(action.groupPhotos.filter((photo) => action.photoIds.includes(photo.id)), action.groupId);
    };
    window.addEventListener('pagehide', handlePageHide);
    return () => window.removeEventListener('pagehide', handlePageHide);
  }, [source]);

  // The grid needs the real size of the area to choose columns x rows
  const resizeObserverRef = useRef(null);
  const contentRef = useCallback((node) => {
    resizeObserverRef.current?.disconnect();
    resizeObserverRef.current = null;
    setContentNode(node);
    if (!node) {
      return;
    }
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setAreaSize({ width, height });
    });
    observer.observe(node);
    resizeObserverRef.current = observer;
  }, []);

  // The wheel zooms the loupe; it needs a non-passive listener to keep the page from scrolling
  useEffect(() => {
    if (!contentNode || !loupeOn) {
      return undefined;
    }
    const handleWheel = (event) => {
      if (!event.target.closest?.('.card-image-area')) {
        return;
      }
      event.preventDefault();
      const step = event.deltaY < 0 ? 1 : -1;
      setZoomIndex((index) => clampLoupeZoomIndex(index + step));
    };
    contentNode.addEventListener('wheel', handleWheel, { passive: false });
    return () => contentNode.removeEventListener('wheel', handleWheel);
  }, [contentNode, loupeOn]);

  const toggleLoupe = () => {
    setLoupeOn((on) => !on);
    setLoupe(null);
  };

  const changeZoom = (step) => {
    setZoomIndex((index) => clampLoupeZoomIndex(index + step));
  };

  const handleLoupeMove = (event, photoId) => {
    if (!loupeOn) {
      return;
    }
    const img = imageRefs.current.get(photoId);
    const box = containedImageBox(img);
    if (!box) {
      return;
    }
    const rect = img.getBoundingClientRect();
    const u = (event.clientX - rect.left - box.left) / box.width;
    const v = (event.clientY - rect.top - box.top) / box.height;
    if (u < 0 || u > 1 || v < 0 || v > 1) {
      setLoupe(null);
      return;
    }

    const boxes = {};
    imageRefs.current.forEach((node, id) => {
      const nodeBox = containedImageBox(node);
      if (nodeBox) {
        boxes[id] = nodeBox;
      }
    });
    setLoupe({ u, v, boxes });
  };

  const isDone = groups.length > 0 && currentGroupIdx >= groups.length;
  const currentGroup = isDone ? null : groups[currentGroupIdx];
  const currentPhotos = currentGroup ? currentGroup.photos : [];
  // Only photos on screen count: a selection must never leak into another group
  const selectedInGroup = currentPhotos
    .filter((photo) => selectedPhotos.includes(photo.id))
    .map((photo) => photo.id);

  const largestPixels = Math.max(0, ...currentPhotos.map(pixelCount));
  const allSameSize = currentPhotos.every((photo) => pixelCount(photo) === largestPixels);

  // Originals next to their WhatsApp copies: said on every card and above them
  const cards = currentPhotos.map((photo, index) => {
    const resolution = describeResolution(photo, largestPixels, allSameSize);
    return { photo, number: index + 1, resolution, messagingCopy: detectMessagingCopy(photo, resolution) };
  });
  const messagingCopies = cards.filter((card) => card.messagingCopy);
  const originals = cards.filter(({ photo }) => photo.has_exif);
  const isMixedGroup = messagingCopies.length > 0 && originals.length > 0;
  const isCardSelected = ({ photo }) => selectedInGroup.includes(photo.id);

  const goToGroup = (index) => {
    if (index < 0 || index >= groups.length) {
      return;
    }
    setCurrentGroupIdx(index);
    setSelectedPhotos([]);
  };

  const leavePage = async () => {
    await commitPending();
    navigate(source.backPath);
  };

  const isPhotoUsingWeb = (photo) => Boolean(photo.has_web && photoVersions[photo.id]);

  // The picture of a card (and of its loupe): the fallback once the picture could not be shown
  const cardSrc = (photo) => (
    source.fallbackSrc && fallbackIds.has(photo.id)
      ? source.fallbackSrc(photo)
      : source.imageSrc(photo, isPhotoUsingWeb(photo))
  );

  const handleImageError = (photo) => {
    if (source.fallbackSrc && !fallbackIds.has(photo.id)) {
      setFallbackIds((current) => new Set(current).add(photo.id));
    }
  };

  const getDisplayedDimensions = (photo) => ({
    width: isPhotoUsingWeb(photo) ? (photo.web_width || photo.width) : photo.width,
    height: isPhotoUsingWeb(photo) ? (photo.web_height || photo.height) : photo.height
  });

  const getDisplayedSize = (photo) => (
    isPhotoUsingWeb(photo) ? (photo.web_size || photo.size) : photo.size
  );

  const handleSelectPhoto = (photoId) => {
    setSelectedPhotos((prev) => (
      prev.includes(photoId)
        ? prev.filter((id) => id !== photoId)
        : [...prev, photoId]
    ));
  };

  const handleSelectByNumber = (number) => {
    if (number < 1 || number > currentPhotos.length) {
      return;
    }
    handleSelectPhoto(currentPhotos[number - 1].id);
  };

  const handleTogglePhotoVersion = (event, photo) => {
    event.stopPropagation();
    if (!photo.has_web) {
      return;
    }

    setPhotoVersions((prev) => ({
      ...prev,
      [photo.id]: !prev[photo.id]
    }));
  };

  // Past the last group the done screen shows, so a delete there can still be undone
  const moveToNextGroup = () => {
    setCurrentGroupIdx((index) => Math.min(index + 1, groups.length));
    setSelectedPhotos([]);
  };

  // No confirmation: the photos disappear at once, and the undo bar keeps the real move
  // waiting for UNDO_MS while the next group is already on screen
  const scheduleDelete = (photoIds) => {
    commitPending();

    const action = {
      id: ++pendingSeqRef.current,
      groupId: currentGroup.id,
      groupIdx: currentGroupIdx,
      groupPhotos: currentGroup.photos,
      selection: selectedInGroup,
      photoIds,
      timer: null
    };
    action.timer = setTimeout(() => {
      if (pendingRef.current?.id === action.id) {
        commitPending();
      }
    }, UNDO_MS);
    pendingRef.current = action;
    // What the undo bar shows: the card numbers and the same image the cards had (already cached)
    // `from` is where the picture is on screen now: the thumbnail flies from there to the bar
    const deletedPhotos = currentPhotos
      .map((photo, index) => ({ photo, number: index + 1 }))
      .filter(({ photo }) => photoIds.includes(photo.id))
      .map(({ photo, number }) => {
        const img = imageRefs.current.get(photo.id);
        const rect = img?.getBoundingClientRect();
        const box = containedImageBox(img);
        return {
          id: photo.id,
          number,
          filename: photo.filename,
          snapshot: snapshotImage(img),
          aspect: box ? box.width / box.height : aspectRatio(photo),
          src: cardSrc(photo),
          from: rect && box
            ? { left: rect.left + box.left, top: rect.top + box.top, width: box.width, height: box.height }
            : null
        };
      });
    setPending({ id: action.id, photos: deletedPhotos });

    setGroups((prev) => prev.map((group) => (
      group.id === action.groupId
        ? { ...group, photos: group.photos.filter((photo) => !photoIds.includes(photo.id)) }
        : group
    )));
    moveToNextGroup();
  };

  const handleDeleteSelected = () => {
    if (selectedInGroup.length === 0) {
      toast.info('Select at least one photo to delete');
      return;
    }
    scheduleDelete(selectedInGroup);
  };

  const handleDeleteOthers = () => {
    if (selectedInGroup.length === 0) {
      toast.info('Press the number of the photo to keep first');
      return;
    }

    const othersToDelete = currentPhotos
      .filter((photo) => !selectedInGroup.includes(photo.id))
      .map((photo) => photo.id);

    if (othersToDelete.length === 0) {
      toast.info('No other photos to delete');
      return;
    }
    scheduleDelete(othersToDelete);
  };

  const handleSkipGroup = async () => {
    try {
      await source.markReviewed(currentGroup);
      moveToNextGroup();
    } catch (error) {
      console.error('Error skipping group:', error);
      toast.error(apiErrorMessage(error, 'Error skipping group'));
    }
  };

  // The listener is registered once and always calls the latest handlers
  const keyHandlerRef = useRef(null);
  keyHandlerRef.current = (event) => {
    if (loading || groups.length === 0 || document.querySelector('.keyboard-shortcuts-overlay')) {
      return;
    }
    if (event.repeat || event.target.closest?.('input, textarea, select, [contenteditable="true"]')) {
      return;
    }

    if ((event.key === 'z' || event.key === 'Z') && !event.altKey && !event.metaKey) {
      if (pendingRef.current) {
        event.preventDefault();
        undoPending();
      }
      return;
    }

    // Leave browser shortcuts (Ctrl+S, Ctrl+1...) alone
    if (event.ctrlKey || event.altKey || event.metaKey) {
      return;
    }

    switch (event.key) {
      case 'ArrowLeft':
        goToGroup(currentGroupIdx - 1);
        return;
      case 'ArrowRight':
        goToGroup(currentGroupIdx + 1);
        return;
      case 'l':
      case 'L':
        toggleLoupe();
        return;
      case '+':
        changeZoom(1);
        return;
      case '-':
        changeZoom(-1);
        return;
      default:
        break;
    }

    if (!currentGroup) {
      return;
    }

    if (event.key >= '1' && event.key <= '9') {
      handleSelectByNumber(parseInt(event.key, 10));
      return;
    }

    switch (event.key) {
      case '0':
        handleDeleteOthers();
        break;
      case 'Delete':
        handleDeleteSelected();
        break;
      case 'Escape':
        setSelectedPhotos([]);
        break;
      case 's':
      case 'S':
        handleSkipGroup();
        break;
      default:
        break;
    }
  };

  useEffect(() => {
    const handleKeyPress = (event) => keyHandlerRef.current(event);
    window.addEventListener('keydown', handleKeyPress);
    return () => window.removeEventListener('keydown', handleKeyPress);
  }, []);

  if (loading) {
    return (
      <div className="compare-loading">
        <Loader className="spinner" size={48} />
        <p>
          Analyzing photos for similarities...
          {analysisProgress !== null && ` ${analysisProgress}%`}
        </p>
      </div>
    );
  }

  if (groups.length === 0) {
    return (
      <div className="compare-empty">
        <h2>No Similar Photos Found</h2>
        <p>{labels.emptyText}</p>
        <button className="btn btn-primary" onClick={() => navigate(source.backPath)}>
          {labels.back}
        </button>
      </div>
    );
  }

  const grid = chooseGrid(currentPhotos.map(aspectRatio), areaSize.width, areaSize.height);
  const lastKey = Math.min(currentPhotos.length, 9);

  return (
    <div className="compare-page">
      <div className="compare-header">
        <button className="btn btn-secondary btn-compact" onClick={leavePage}>
          <ArrowLeft size={18} />
          Back
        </button>

        <h2>{labels.title}</h2>

        <div className="compare-progress">
          <ProgressBar current={Math.min(currentGroupIdx + 1, groups.length)} total={groups.length} />
        </div>

        {/* Hangs from the header's right corner: it covers only a strip of the next group */}
        {pending ? (
          <div className="undo-bar" role="status" key={pending.id}>
            <div className="undo-thumbs">
              {pending.photos.slice(0, UNDO_MAX_THUMBS).map((photo) => {
                const height = undoThumbHeight(pending.photos.length);
                const width = Math.round(height * Math.max(0.6, Math.min(1.8, photo.aspect)));
                return (
                  <div
                    className="undo-thumb"
                    key={photo.id}
                    title={photo.filename}
                    style={{ width, height }}
                    ref={(node) => {
                      if (node) {
                        undoThumbRefs.current.set(photo.id, node);
                      } else {
                        undoThumbRefs.current.delete(photo.id);
                      }
                    }}
                  >
                    {photo.snapshot ? (
                      <div
                        className="undo-thumb-picture"
                        ref={(node) => {
                          if (node && !node.contains(photo.snapshot)) {
                            node.appendChild(photo.snapshot);
                          }
                        }}
                      />
                    ) : (
                      <img className="undo-thumb-picture" src={photo.src} alt={photo.filename} />
                    )}
                    <span className="undo-thumb-number">{photo.number}</span>
                    <svg className="undo-check" viewBox="0 0 52 52" aria-hidden="true">
                      <circle cx="26" cy="26" r="23" />
                      <path d="M15 27 l7 7 l15 -16" />
                    </svg>
                  </div>
                );
              })}
              {pending.photos.length > UNDO_MAX_THUMBS && (
                <span className="undo-thumbs-more">+{pending.photos.length - UNDO_MAX_THUMBS}</span>
              )}
            </div>
            <div className="undo-actions">
              <span>{labels.deleted} {pending.photos.map((photo) => photo.number).join(', ')}</span>
              <button className="btn btn-secondary btn-compact" onClick={undoPending}>
                <Undo2 size={16} />
                Undo <kbd>Z</kbd>
              </button>
            </div>
            <div className="undo-countdown" style={{ animationDuration: `${UNDO_MS}ms` }} />
          </div>
        ) : currentGroup && (
          <div className="compare-stats">
            {currentPhotos.length} similar · <kbd>1</kbd>{lastKey > 1 && <>–<kbd>{lastKey}</kbd></>} pick the one to keep
          </div>
        )}
      </div>

      {isMixedGroup && (
        <OriginalsNotice
          originals={originals}
          copies={messagingCopies}
          onlyCopiesSelected={messagingCopies.some(isCardSelected) && !originals.some(isCardSelected)}
          deleteLabel={labels.delete}
        />
      )}

      <div className="compare-content" ref={contentRef}>
        {isDone ? (
          <div className="compare-done">
            <h2>All groups reviewed!</h2>
            <button className="btn btn-primary" onClick={leavePage}>
              {labels.back}
            </button>
          </div>
        ) : (
          <div
            className={`photos-grid ${loupeOn ? 'loupe-on' : ''}`}
            onMouseLeave={() => setLoupe(null)}
            style={{
              gridTemplateColumns: `repeat(${grid.columns}, minmax(0, 1fr))`,
              gridTemplateRows: `repeat(${grid.rows}, minmax(0, 1fr))`
            }}
          >
            {cards.map(({ photo, resolution, messagingCopy }, index) => {
              const showingWeb = isPhotoUsingWeb(photo);
              const displayedDimensions = getDisplayedDimensions(photo);
              const displayedSize = getDisplayedSize(photo);
              const isSelected = selectedPhotos.includes(photo.id);
              const imageSrc = cardSrc(photo);
              const lensBox = loupeOn && loupe ? loupe.boxes[photo.id] : null;

              return (
                <div
                  key={`${photo.id}-${showingWeb ? 'web' : 'original'}`}
                  className={`photo-card ${isSelected ? 'selected' : ''}`}
                  onClick={() => handleSelectPhoto(photo.id)}
                >
                  <div
                    className="card-image-area"
                    onMouseMove={(event) => handleLoupeMove(event, photo.id)}
                  >
                    <div className="card-number">
                      {isSelected ? <Check size={16} /> : index + 1}
                    </div>

                    {/* A WhatsApp photo has a single version, and "Original" on a copy would mislead */}
                    {source.webVersions && (photo.has_web || !photo.is_whatsapp) && (
                      <button
                        className={`card-version-btn ${showingWeb ? 'is-web' : ''}`}
                        onClick={(event) => handleTogglePhotoVersion(event, photo)}
                        disabled={!photo.has_web}
                        title={photo.has_web ? 'Toggle Web/Original' : 'Web version not available'}
                      >
                        {showingWeb ? <Monitor size={14} /> : <FileImage size={14} />}
                        {showingWeb ? 'Web' : (messagingCopy ? 'Full size' : 'Original')}
                      </button>
                    )}

                    <img
                      onError={() => handleImageError(photo)}
                      ref={(node) => {
                        if (node) {
                          imageRefs.current.set(photo.id, node);
                        } else {
                          imageRefs.current.delete(photo.id);
                        }
                      }}
                      src={imageSrc}
                      alt={photo.filename}
                      className="card-image"
                    />

                    {lensBox && (
                      <LoupeLens
                        box={lensBox}
                        u={loupe.u}
                        v={loupe.v}
                        zoom={LOUPE_ZOOM_LEVELS[zoomIndex]}
                        src={imageSrc}
                      />
                    )}

                    <div className="card-badges">
                      <span className={`resolution-badge resolution-${resolution.kind}`}>
                        {resolution.label}
                      </span>
                      {isMixedGroup && photo.has_exif && (
                        <span className="original-badge" title="Keeps what the camera wrote: date, camera, GPS">
                          <Camera size={13} /> Original · EXIF
                        </span>
                      )}
                      {messagingCopy && (
                        <span className="messaging-badge" title={messagingCopy.title}>
                          {messagingCopy.label}
                        </span>
                      )}
                      {photo.is_favorite && (
                        <span className="favorite-badge" title="Marked as favorite">
                          <Star size={12} fill="currentColor" /> Favorite
                        </span>
                      )}
                      {source.fallbackSrc && fallbackIds.has(photo.id) && (
                        <span className="messaging-badge" title="The original cannot be shown here: this is its thumbnail">
                          Thumbnail
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="card-info">
                    <span className="filename" title={photo.filepath || photo.filename}>
                      {index < 9 && <kbd>{index + 1}</kbd>}
                      {photo.filename}
                    </span>
                    <span className="details">
                      {displayedDimensions.width || '?'}×{displayedDimensions.height || '?'}
                      {' · '}
                      {formatFileSize(displayedSize)}
                    </span>
                    <input
                      type="checkbox"
                      className="card-checkbox"
                      checked={isSelected}
                      // The click must not reach the card, which would toggle the selection back
                      onClick={(event) => event.stopPropagation()}
                      onChange={() => handleSelectPhoto(photo.id)}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="compare-footer">
        <button
          className="btn btn-secondary btn-compact"
          onClick={() => goToGroup(currentGroupIdx - 1)}
          disabled={currentGroupIdx === 0}
        >
          <ChevronLeft size={18} />
          Previous <kbd>←</kbd>
        </button>

        <button
          className={`btn btn-secondary btn-compact loupe-btn ${loupeOn ? 'active' : ''}`}
          onClick={toggleLoupe}
          disabled={!currentGroup}
          title="Magnify the same spot of every photo. Wheel or +/- to zoom"
        >
          <ZoomIn size={18} />
          Loupe{loupeOn && ` ${LOUPE_ZOOM_LEVELS[zoomIndex]}×`} <kbd>L</kbd>
        </button>

        <button className="btn btn-info btn-compact" onClick={handleSkipGroup} disabled={!currentGroup}>
          <SkipForward size={18} />
          Skip group <kbd>S</kbd>
        </button>

        <button
          className="btn btn-danger btn-compact"
          onClick={handleDeleteSelected}
          disabled={selectedInGroup.length === 0}
        >
          <Trash2 size={18} />
          {labels.delete} selected ({selectedInGroup.length}) <kbd>Del</kbd>
        </button>

        <button
          className="btn btn-warning btn-compact"
          onClick={handleDeleteOthers}
          disabled={selectedInGroup.length === 0}
        >
          <Trash2 size={18} />
          Keep selected, {labels.delete.toLowerCase()} others <kbd>0</kbd>
        </button>

        <button
          className="btn btn-secondary btn-compact"
          onClick={() => goToGroup(currentGroupIdx + 1)}
          disabled={currentGroupIdx >= groups.length - 1}
        >
          Next <kbd>→</kbd>
          <ChevronRight size={18} />
        </button>
      </div>
    </div>
  );
}

export default Compare;
