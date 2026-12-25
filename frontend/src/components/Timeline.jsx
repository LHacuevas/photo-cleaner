import { useEffect, useMemo, useRef, useState } from 'react';
import { photosAPI } from '../services/api';

// Minimum distance (px) between two date labels on the bar
const MIN_LABEL_GAP = 56;

function parseDate(isoDate) {
  // "2024-05-01T10:00:00": local wall-clock time, as the camera recorded it
  return isoDate ? new Date(isoDate) : null;
}

function formatDay(isoDate) {
  const date = parseDate(isoDate);
  return date ? date.toLocaleDateString('es-ES', { day: 'numeric', month: 'short', year: 'numeric' }) : 'Sin fecha';
}

const DAY_MS = 24 * 60 * 60 * 1000;

// Granularity of the marks: years for long spans, months for a season, days for a trip
const GRANULARITIES = {
  year: { keyLength: 4, label: (iso) => iso.slice(0, 4) },
  month: {
    keyLength: 7,
    label: (iso) => parseDate(iso).toLocaleDateString('es-ES', { month: 'short', year: 'numeric' })
  },
  day: {
    keyLength: 10,
    label: (iso) => parseDate(iso).toLocaleDateString('es-ES', { day: 'numeric', month: 'short' })
  }
};

function pickGranularity(firstIso, lastIso) {
  const spanDays = (parseDate(lastIso) - parseDate(firstIso)) / DAY_MS;
  if (spanDays >= 2 * 365) {
    return GRANULARITIES.year;
  }
  return spanDays >= 60 ? GRANULARITIES.month : GRANULARITIES.day;
}

// Indexes where a new year, month or day begins. Only meaningful when sorted by date.
function dateMarks(photos) {
  const dated = photos.filter((photo) => photo.date_taken);
  if (dated.length === 0) {
    return { marks: [], undatedFrom: null };
  }
  const { keyLength, label } = pickGranularity(dated[0].date_taken, dated[dated.length - 1].date_taken);

  const marks = [];
  let previousKey = null;
  let undatedFrom = null;
  photos.forEach((photo, index) => {
    if (!photo.date_taken) {
      if (undatedFrom === null) {
        undatedFrom = index;
      }
      return;
    }
    const key = photo.date_taken.slice(0, keyLength);
    if (key !== previousKey) {
      marks.push({ index, label: label(photo.date_taken) });
      previousKey = key;
    }
  });
  return { marks, undatedFrom };
}

// Scrubber over the whole list: every photo gets the same width. Click or drag to jump;
// the photo under the pointer is previewed and opened on release.
const projectThumb = (photo) => photosAPI.getFile(photo.id, true, false, photo.phash);

// `thumbSrc`: where a photo's thumbnail is (the archive review passes the catalog's)
function Timeline({
  photos, currentIndex, sortMode, onSortChange, windowStart, windowSize, onSeek, thumbSrc = projectThumb
}) {
  const trackRef = useRef(null);
  const [trackWidth, setTrackWidth] = useState(0);
  const [hoverIndex, setHoverIndex] = useState(null);
  const [dragging, setDragging] = useState(false);
  const total = photos.length;
  const byDate = sortMode === 'date';

  useEffect(() => {
    const track = trackRef.current;
    if (!track) {
      return undefined;
    }
    const observer = new ResizeObserver(() => setTrackWidth(track.clientWidth));
    observer.observe(track);
    setTrackWidth(track.clientWidth);
    return () => observer.disconnect();
  }, []);

  const { marks, undatedFrom } = useMemo(
    () => (byDate ? dateMarks(photos) : { marks: [], undatedFrom: null }),
    [photos, byDate]
  );

  // Drop labels that would overlap the previous visible one
  const visibleMarks = useMemo(() => {
    const result = [];
    let lastX = -Infinity;
    marks.forEach((mark) => {
      const x = (mark.index / total) * trackWidth;
      if (x - lastX >= MIN_LABEL_GAP) {
        result.push(mark);
        lastX = x;
      }
    });
    return result;
  }, [marks, total, trackWidth]);

  const percent = (index) => `${(index / total) * 100}%`;

  const indexAt = (clientX) => {
    const rect = trackRef.current.getBoundingClientRect();
    const ratio = (clientX - rect.left) / rect.width;
    return Math.max(0, Math.min(total - 1, Math.floor(ratio * total)));
  };

  const handlePointerDown = (event) => {
    if (event.button !== 0) {
      return;
    }
    event.currentTarget.setPointerCapture(event.pointerId);
    setDragging(true);
    setHoverIndex(indexAt(event.clientX));
  };

  const handlePointerMove = (event) => {
    setHoverIndex(indexAt(event.clientX));
  };

  const handlePointerUp = (event) => {
    if (!dragging) {
      return;
    }
    setDragging(false);
    onSeek(indexAt(event.clientX));
  };

  const previewIndex = hoverIndex ?? null;
  const previewPhoto = previewIndex !== null ? photos[previewIndex] : null;
  const currentPhoto = photos[currentIndex];

  return (
    <div className="timeline">
      <div className="timeline-sort" role="group" aria-label="Ordenar las fotos">
        <button
          className={sortMode === 'name' ? 'active' : ''}
          onClick={() => onSortChange('name')}
          title="Ordenar por nombre de archivo"
        >
          Nombre
        </button>
        <button
          className={byDate ? 'active' : ''}
          onClick={() => onSortChange('date')}
          title="Ordenar por fecha de captura (las fotos sin fecha van al final)"
        >
          Fecha
        </button>
      </div>

      <div
        className={`timeline-track ${dragging ? 'dragging' : ''}`}
        ref={trackRef}
        role="slider"
        aria-label="Barra temporal"
        aria-valuemin={1}
        aria-valuemax={total}
        aria-valuenow={currentIndex + 1}
        aria-valuetext={currentPhoto ? `${currentPhoto.filename}, ${formatDay(currentPhoto.date_taken)}` : undefined}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={() => setDragging(false)}
        onPointerLeave={() => !dragging && setHoverIndex(null)}
      >
        <div className="timeline-rail" />

        {undatedFrom !== null && (
          <div
            className="timeline-undated"
            style={{ left: percent(undatedFrom), width: percent(total - undatedFrom) }}
            title="Fotos sin fecha"
          >
            {((total - undatedFrom) / total) * trackWidth > MIN_LABEL_GAP && <span>Sin fecha</span>}
          </div>
        )}

        {visibleMarks.map((mark) => (
          <div key={mark.index} className="timeline-mark" style={{ left: percent(mark.index) }}>
            <span>{mark.label}</span>
          </div>
        ))}

        <div
          className="timeline-window"
          style={{ left: percent(windowStart), width: percent(Math.min(windowSize, total - windowStart)) }}
        />

        <div className="timeline-handle" style={{ left: percent(currentIndex + 0.5) }} />

        {previewPhoto && (
          <div
            className="timeline-preview"
            style={{ left: `clamp(70px, ${percent(previewIndex + 0.5)}, calc(100% - 70px))` }}
          >
            {/* Without a thumbnail this would download the full original on every hover */}
            {previewPhoto.has_thumb && (
              <img src={thumbSrc(previewPhoto)} alt="" />
            )}
            <strong>{formatDay(previewPhoto.date_taken)}</strong>
            <span>{previewPhoto.filename}</span>
            <span className="timeline-preview-position">{previewIndex + 1} / {total}</span>
          </div>
        )}
      </div>

      <div className="timeline-current" title={currentPhoto?.filename}>
        {currentPhoto ? formatDay(currentPhoto.date_taken) : ''}
      </div>
    </div>
  );
}

export default Timeline;
