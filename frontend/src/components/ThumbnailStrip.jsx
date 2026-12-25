import { useEffect, useRef } from 'react';
import { ChevronLeft, ChevronRight, Crosshair, PlayCircle, Star } from 'lucide-react';
import { photosAPI } from '../services/api';

const FALLBACK_THUMB_WIDTH = 72;
// Wheel travel (px) that turns one page; trackpads send many small deltas
const WHEEL_PAGE_DELTA = 60;
const WHEEL_COOLDOWN_MS = 250;

const projectThumb = (photo) => photosAPI.getFile(photo.id, Boolean(photo.has_thumb), false, photo.phash);

// One page of thumbnails that fits the width. The arrows and the mouse wheel turn pages
// without changing the current photo; click opens a photo, Ctrl/Cmd+click toggles selection.
// `thumbSrc`: where a photo's thumbnail is (the archive review passes the catalog's). A photo with
// `is_discarded` is shown dimmed, one with `is_video` with a play badge.
function ThumbnailStrip({
  photos, currentIndex, selectedIds, stripWindow, onSelect, onToggleSelection, thumbSrc = projectThumb
}) {
  const thumbsRef = useRef(null);
  const wheelRef = useRef({ delta: 0, lastPage: 0 });
  const { start, pageSize, setPageSize, showPage, showCurrent, canGoBack, canGoForward, currentVisible } = stripWindow;
  const pagePhotos = photos.slice(start, start + pageSize);

  // As many thumbnails as fit
  useEffect(() => {
    const container = thumbsRef.current;
    if (!container) {
      return undefined;
    }
    const measure = () => {
      const thumbnail = container.querySelector('.thumbnail');
      const thumbWidth = thumbnail?.offsetWidth || FALLBACK_THUMB_WIDTH;
      const gap = parseFloat(getComputedStyle(container).columnGap) || 0;
      const size = Math.max(1, Math.floor((container.clientWidth + gap) / (thumbWidth + gap)));
      setPageSize(size);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    return () => observer.disconnect();
  }, [setPageSize]);

  const handleWheel = (event) => {
    const wheel = wheelRef.current;
    const delta = Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY;
    wheel.delta += delta;
    const now = Date.now();
    if (Math.abs(wheel.delta) < WHEEL_PAGE_DELTA || now - wheel.lastPage < WHEEL_COOLDOWN_MS) {
      return;
    }
    showPage(wheel.delta > 0 ? 1 : -1);
    wheel.delta = 0;
    wheel.lastPage = now;
  };

  const lastShown = Math.min(start + pageSize, photos.length);

  return (
    <div className="thumbnail-strip" onWheel={handleWheel}>
      <button
        className="strip-page-btn"
        onClick={() => showPage(-1)}
        disabled={!canGoBack}
        title="Página anterior de miniaturas (rueda del ratón)"
      >
        <ChevronLeft size={22} />
      </button>

      <div className="strip-thumbs" ref={thumbsRef}>
        {pagePhotos.map((photo, offset) => {
          const index = start + offset;
          const isSelected = selectedIds.has(photo.id);

          return (
            <div
              key={photo.id}
              className={`thumbnail ${index === currentIndex ? 'active' : ''} ${isSelected ? 'selected' : ''}`
                + `${photo.is_discarded ? ' discarded' : ''}`}
              onClick={(event) => {
                if (event.ctrlKey || event.metaKey) {
                  onToggleSelection(photo.id);
                  return;
                }
                onSelect(index);
              }}
              title={`${photo.filename}\n${isSelected ? 'Ctrl+clic para quitarla de la selección' : 'Ctrl+clic para seleccionarla'}`}
            >
              <img src={thumbSrc(photo)} alt={photo.filename} loading="lazy" />
              {photo.is_video && <PlayCircle className="video-badge" size={16} />}
              {photo.is_favorite && <Star className="fav-badge" size={16} />}
              {isSelected && <div className="selection-badge">OK</div>}
            </div>
          );
        })}
      </div>

      <div className="strip-side">
        <button
          className="strip-page-btn"
          onClick={() => showPage(1)}
          disabled={!canGoForward}
          title="Página siguiente de miniaturas (rueda del ratón)"
        >
          <ChevronRight size={22} />
        </button>
        <span className="strip-range">
          {start + 1}–{lastShown}
        </span>
        {!currentVisible && (
          <button className="strip-current-btn" onClick={showCurrent} title="Volver a la foto actual">
            <Crosshair size={14} />
          </button>
        )}
      </div>
    </div>
  );
}

export default ThumbnailStrip;
