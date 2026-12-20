import { useCallback, useEffect, useRef, useState } from 'react';

function clampStart(start, total, pageSize) {
  return Math.max(0, Math.min(start, total - pageSize));
}

// Where the strip should start so that `index` is visible. Stepping just past either edge
// turns the page (the photo lands at the near edge); a longer jump centers the photo.
function startShowing(start, index, pageSize) {
  if (index >= start && index < start + pageSize) {
    return start;
  }
  if (index >= start + pageSize && index < start + 2 * pageSize) {
    return index;
  }
  if (index < start && index >= start - pageSize) {
    return index - pageSize + 1;
  }
  return index - Math.floor(pageSize / 2);
}

// The page of thumbnails shown by the strip. It follows the current photo, but can be paged
// independently to browse without changing the photo on screen.
function useStripWindow(currentIndex, total) {
  const [pageSize, setPageSize] = useState(12);
  const [start, setStart] = useState(0);
  const totalRef = useRef(total);
  totalRef.current = total;

  // Follow the current photo (only when it moves: paging away must not snap back)
  useEffect(() => {
    setStart((prev) => clampStart(startShowing(prev, currentIndex, pageSize), totalRef.current, pageSize));
  }, [currentIndex, pageSize]);

  // Keep the window inside the list when it shrinks or grows (deletions, progressive load)
  useEffect(() => {
    setStart((prev) => clampStart(prev, total, pageSize));
  }, [total, pageSize]);

  const showPage = useCallback((direction) => {
    setStart((prev) => clampStart(prev + direction * pageSize, totalRef.current, pageSize));
  }, [pageSize]);

  const showCurrent = useCallback(() => {
    setStart(clampStart(currentIndex - Math.floor(pageSize / 2), totalRef.current, pageSize));
  }, [currentIndex, pageSize]);

  return {
    start,
    pageSize,
    setPageSize,
    showPage,
    showCurrent,
    canGoBack: start > 0,
    canGoForward: start + pageSize < total,
    currentVisible: currentIndex >= start && currentIndex < start + pageSize
  };
}

export default useStripWindow;
