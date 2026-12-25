import { useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Info, LocateFixed, MapPin, X } from 'lucide-react';
import { formatFileSize } from '../utils/format';
import LoupeLens, { containedImageBox } from './Loupe';

const MAP_MARGIN_DEGREES = 0.02;

function mapUrls(latitude, longitude) {
  const bbox = [
    longitude - MAP_MARGIN_DEGREES,
    latitude - MAP_MARGIN_DEGREES,
    longitude + MAP_MARGIN_DEGREES,
    latitude + MAP_MARGIN_DEGREES
  ].join('%2C');

  return {
    embed: `https://www.openstreetmap.org/export/embed.html?bbox=${bbox}&layer=mapnik&marker=${latitude}%2C${longitude}`,
    link: `https://www.openstreetmap.org/?mlat=${latitude}&mlon=${longitude}#map=14/${latitude}/${longitude}`
  };
}

// Wheel to zoom, drag to pan. Give it a `key` per image so zoom resets when the image changes.
// If `src` cannot be shown (a format the browser does not read, a disk unplugged), `fallbackSrc` is.
// With `loupeZoom` the pointer shows a magnifying lens and the wheel calls `onLoupeWheel(±1)` instead.
function ZoomableImage({ src, alt, fallbackSrc, onFallback, loupeZoom = null, onLoupeWheel }) {
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [isPanning, setIsPanning] = useState(false);
  // Pointer position as a fraction of the picture (u, v) and where the picture is in the stage
  const [lens, setLens] = useState(null);
  const panStartRef = useRef({ x: 0, y: 0, panX: 0, panY: 0 });
  const stageRef = useRef(null);
  const imgRef = useRef(null);
  // The wheel listener is registered once: it reads the loupe through a ref
  const loupeRef = useRef({ loupeZoom, onLoupeWheel });
  loupeRef.current = { loupeZoom, onLoupeWheel };

  // React's onWheel is passive (preventDefault is ignored), so listen natively
  useEffect(() => {
    const stage = stageRef.current;
    const handleWheel = (event) => {
      event.preventDefault();
      if (loupeRef.current.loupeZoom) {
        loupeRef.current.onLoupeWheel?.(event.deltaY < 0 ? 1 : -1);
        return;
      }
      const delta = event.deltaY > 0 ? -0.15 : 0.15;
      setZoom((prev) => {
        const next = Math.min(8, Math.max(1, +(prev + delta).toFixed(2)));
        if (next === 1) {
          setPan({ x: 0, y: 0 });
        }
        return next;
      });
    };

    stage.addEventListener('wheel', handleWheel, { passive: false });
    return () => stage.removeEventListener('wheel', handleWheel);
  }, []);

  const handlePointerDown = (event) => {
    if (zoom <= 1) {
      return;
    }

    event.preventDefault();
    setIsPanning(true);
    panStartRef.current = { x: event.clientX, y: event.clientY, panX: pan.x, panY: pan.y };
  };

  const updateLens = (event) => {
    const img = imgRef.current;
    const box = containedImageBox(img);
    if (!box) {
      setLens(null);
      return;
    }
    const imgRect = img.getBoundingClientRect();
    const stageRect = stageRef.current.getBoundingClientRect();
    const u = (event.clientX - imgRect.left - box.left) / box.width;
    const v = (event.clientY - imgRect.top - box.top) / box.height;
    if (u < 0 || u > 1 || v < 0 || v > 1) {
      setLens(null);
      return;
    }
    setLens({
      u,
      v,
      box: { ...box, left: imgRect.left - stageRect.left + box.left, top: imgRect.top - stageRect.top + box.top }
    });
  };

  const handlePointerMove = (event) => {
    if (!isPanning) {
      if (loupeZoom) {
        updateLens(event);
      }
      return;
    }

    setLens(null);
    setPan({
      x: panStartRef.current.panX + event.clientX - panStartRef.current.x,
      y: panStartRef.current.panY + event.clientY - panStartRef.current.y
    });
  };

  const stopPanning = () => setIsPanning(false);

  const shownSrc = failed ? fallbackSrc : src;

  return (
    <div
      ref={stageRef}
      className={`main-photo-stage ${zoom > 1 ? 'is-zoomed' : ''} ${isPanning ? 'is-panning' : ''} ${loupeZoom ? 'loupe-on' : ''}`}
      onPointerMove={handlePointerMove}
      onPointerUp={stopPanning}
      onPointerLeave={() => {
        stopPanning();
        setLens(null);
      }}
    >
      <img
        ref={imgRef}
        src={shownSrc}
        alt={alt}
        className="main-photo"
        onPointerDown={handlePointerDown}
        onError={() => {
          if (fallbackSrc && !failed) {
            setFailed(true);
            onFallback?.();
          }
        }}
        draggable={false}
        style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }}
      />
      {loupeZoom && lens && (
        <LoupeLens box={lens.box} u={lens.u} v={lens.v} zoom={loupeZoom} src={shownSrc} />
      )}
    </div>
  );
}

function VideoPlayer({ src, poster, fallbackSrc, onFallback }) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return (
      <div className="main-photo-stage">
        <img src={fallbackSrc} alt="" className="main-photo" draggable={false} />
      </div>
    );
  }
  return (
    <div className="main-photo-stage">
      <video
        src={src}
        poster={poster}
        className="main-photo"
        controls
        preload="metadata"
        onError={() => {
          setFailed(true);
          onFallback?.();
        }}
      />
    </div>
  );
}

// Main photo with its collapsible info panel (metadata, map, undo-delete notice).
// For the archive review: `fallbackSrc` (the thumbnail, when the original cannot be shown),
// `video` (plays it), `versionLabel` (what "Showing:" says), `details` (more lines for the panel),
// `discarded` (dims the photo) and `deleteNotice.message`. Without `onShowOnMap` / `onShowNearby`
// the minimap has no buttons. `loupeZoom` (a magnification, or null) turns on the loupe and the
// wheel then calls `onLoupeWheel(+1 / -1)`.
function PhotoViewer({
  photo,
  src,
  isShowingWebVersion,
  onPrevious,
  onNext,
  deleteNotice,
  onUndoDelete,
  onDismissDeleteNotice,
  onShowOnMap,
  onShowNearby,
  fallbackSrc,
  video = false,
  versionLabel,
  details,
  discarded = false,
  loupeZoom = null,
  onLoupeWheel
}) {
  const [infoCollapsed, setInfoCollapsed] = useState(false);
  // The original could not be shown and the thumbnail is on screen instead (reset per photo by `key`)
  const [showingFallback, setShowingFallback] = useState(false);
  const [shownSrc, setShownSrc] = useState(src);
  if (shownSrc !== src) {
    setShownSrc(src);
    setShowingFallback(false);
  }

  const displayedWidth = isShowingWebVersion ? (photo.web_width || photo.width) : photo.width;
  const displayedHeight = isShowingWebVersion ? (photo.web_height || photo.height) : photo.height;
  const displayedSize = isShowingWebVersion ? (photo.web_size || photo.size) : photo.size;
  const hasGpsCoordinates = photo.gps_latitude != null && photo.gps_longitude != null;
  const map = hasGpsCoordinates ? mapUrls(photo.gps_latitude, photo.gps_longitude) : null;

  return (
    <div className="gallery-viewer">
      <button className="nav-btn nav-prev" onClick={onPrevious}>
        <ChevronLeft size={32} />
      </button>

      <div className="photo-container">
        <div className="viewer-layout">
          <div className={`photo-info ${infoCollapsed ? 'is-collapsed' : ''}`}>
            <button
              className="photo-info-toggle"
              onClick={() => setInfoCollapsed((prev) => !prev)}
              title={infoCollapsed ? 'Mostrar la información' : 'Ocultar la información'}
            >
              <Info size={16} />
              <span>{infoCollapsed ? 'Info' : 'Ocultar'}</span>
            </button>

            {!infoCollapsed && (
              <>
                <h3>{photo.filename}</h3>
                <span className="version-indicator">
                  Viendo: {showingFallback
                    ? 'Miniatura (el original no se puede mostrar aquí)'
                    : versionLabel || (isShowingWebVersion ? 'Versión web' : 'Original')}
                </span>
                {details}
                <span className="photo-meta">
                  Resolución: {displayedWidth || '?'} x {displayedHeight || '?'}
                </span>
                <span className="photo-meta">
                  Tamaño: {formatFileSize(displayedSize)}
                </span>
                {photo.camera_model && (
                  <span className="photo-meta">
                    Cámara: {photo.camera_model}
                  </span>
                )}
                {photo.lens_model && (
                  <span className="photo-meta">
                    Objetivo: {photo.lens_model}
                  </span>
                )}
                {photo.date_taken && (
                  <span className="photo-meta">
                    Fecha: {new Date(photo.date_taken).toLocaleString('es-ES')}
                  </span>
                )}
                {hasGpsCoordinates && (
                  <>
                    <span className="photo-meta">
                      Ubicación: {photo.gps_latitude}, {photo.gps_longitude}
                    </span>
                    <div className="photo-map">
                      <iframe
                        title={`Mapa de ${photo.filename}`}
                        src={map.embed}
                        className="photo-map-frame"
                        loading="lazy"
                        referrerPolicy="no-referrer-when-downgrade"
                      />
                      {(onShowOnMap || onShowNearby) && (
                        <div className="photo-map-actions">
                          {onShowOnMap && (
                            <button className="btn btn-secondary" onClick={onShowOnMap} title="Ver en el mapa de fotos (M)">
                              <MapPin size={14} />
                              Ver en el mapa
                            </button>
                          )}
                          {onShowNearby && (
                            <button className="btn btn-secondary" onClick={onShowNearby} title="Fotos hechas a menos de 1 km">
                              <LocateFixed size={14} />
                              Fotos cercanas
                            </button>
                          )}
                        </div>
                      )}
                      <a href={map.link} target="_blank" rel="noreferrer" className="photo-map-link">
                        Abrir en OpenStreetMap
                      </a>
                    </div>
                  </>
                )}
              </>
            )}

            {/* Outside the collapsible part: Undo must stay reachable with the panel hidden */}
            {deleteNotice && (
              <div className="delete-notice">
                <div className="delete-notice-text">
                  <span>{deleteNotice.message || `${deleteNotice.filename} movida a cancellate.`}</span>
                </div>
                <div className="delete-notice-actions">
                  <button className="btn btn-secondary" onClick={onUndoDelete}>
                    Deshacer
                  </button>
                  <button className="delete-notice-close" onClick={onDismissDeleteNotice} title="Cerrar">
                    <X size={16} />
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className={`viewer-media${discarded ? ' is-discarded' : ''}`}>
            {video ? (
              <VideoPlayer
                key={src}
                src={src}
                poster={fallbackSrc}
                fallbackSrc={fallbackSrc}
                onFallback={() => setShowingFallback(true)}
              />
            ) : (
              <ZoomableImage
                key={src}
                src={src}
                alt={photo.filename}
                fallbackSrc={fallbackSrc}
                onFallback={() => setShowingFallback(true)}
                loupeZoom={loupeZoom}
                onLoupeWheel={onLoupeWheel}
              />
            )}
          </div>
        </div>
      </div>

      <button className="nav-btn nav-next" onClick={onNext}>
        <ChevronRight size={32} />
      </button>
    </div>
  );
}

export default PhotoViewer;
