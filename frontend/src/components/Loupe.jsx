import { ZoomIn } from 'lucide-react';
import './Loupe.css';

// Loupe magnification, relative to the photo as shown on screen
export const LOUPE_ZOOM_LEVELS = [1.5, 2, 3, 4, 6, 8, 12];
export const DEFAULT_LOUPE_ZOOM_INDEX = 2;

export const clampLoupeZoomIndex = (index) => Math.max(0, Math.min(LOUPE_ZOOM_LEVELS.length - 1, index));

// Where the picture really is inside its <img> (object-fit: contain leaves bars around it),
// relative to the element. Null while the image has not loaded.
export function containedImageBox(img) {
  if (!img || !img.naturalWidth || !img.naturalHeight) {
    return null;
  }
  const { width, height } = img.getBoundingClientRect();
  const scale = Math.min(width / img.naturalWidth, height / img.naturalHeight);
  const boxWidth = img.naturalWidth * scale;
  const boxHeight = img.naturalHeight * scale;
  return {
    left: (width - boxWidth) / 2,
    top: (height - boxHeight) / 2,
    width: boxWidth,
    height: boxHeight
  };
}

// The lens over the relative point (u, v) of a picture drawn in `box` (coordinates of the
// lens' positioned parent)
function lensStyle(box, u, v, zoom, src) {
  const size = Math.round(Math.max(120, Math.min(320, Math.min(box.width, box.height) * 0.6)));
  const centerX = box.left + u * box.width;
  const centerY = box.top + v * box.height;
  return {
    width: size,
    height: size,
    left: centerX - size / 2,
    top: centerY - size / 2,
    backgroundImage: `url("${src}")`,
    backgroundSize: `${box.width * zoom}px ${box.height * zoom}px`,
    backgroundPosition: `${size / 2 - u * box.width * zoom}px ${size / 2 - v * box.height * zoom}px`
  };
}

function LoupeLens({ box, u, v, zoom, src }) {
  return (
    <div className="loupe-lens" style={lensStyle(box, u, v, zoom, src)}>
      <span className="loupe-zoom">{zoom}×</span>
    </div>
  );
}

// Header button of the photo viewer's loupe (see hooks/useLoupe)
export function LoupeButton({ loupe }) {
  return (
    <button
      className={`btn btn-secondary loupe-btn ${loupe.zoom ? 'active' : ''}`}
      onClick={loupe.toggle}
      title="Lupa: ampliar el punto bajo el cursor (L). Rueda o +/- para el aumento"
    >
      <ZoomIn size={20} />
      {loupe.zoom && `${loupe.zoom}×`}
    </button>
  );
}

export default LoupeLens;
