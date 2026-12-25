import { useState } from 'react';
import { clampLoupeZoomIndex, DEFAULT_LOUPE_ZOOM_INDEX, LOUPE_ZOOM_LEVELS } from '../components/Loupe';

// Shared by the gallery and the archive review: the loupe stays on (and at its zoom) from one
// visit to the next
const STORAGE_KEY = 'gallery.loupe';

function storedLoupe() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
    return {
      on: saved?.on === true,
      zoomIndex: Number.isInteger(saved?.zoomIndex) ? clampLoupeZoomIndex(saved.zoomIndex) : DEFAULT_LOUPE_ZOOM_INDEX
    };
  } catch {
    return { on: false, zoomIndex: DEFAULT_LOUPE_ZOOM_INDEX };
  }
}

// The loupe of the photo viewer: `zoom` is the magnification while on, null while off
function useLoupe() {
  const [loupe, setLoupe] = useState(storedLoupe);

  const update = (change) => {
    setLoupe((prev) => {
      const next = { ...prev, ...change(prev) };
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      } catch {
        // private mode: the loupe just won't be remembered
      }
      return next;
    });
  };

  return {
    zoom: loupe.on ? LOUPE_ZOOM_LEVELS[loupe.zoomIndex] : null,
    toggle: () => update((prev) => ({ on: !prev.on })),
    // +1 / -1 a step; nothing while off
    changeZoom: (step) => update((prev) => (prev.on ? { zoomIndex: clampLoupeZoomIndex(prev.zoomIndex + step) } : {}))
  };
}

export default useLoupe;
