// "Where I left off" in a folder: the last photo viewed in the gallery (whole folder, no filter).
// Kept in this browser only; losing it just means starting again from the first photo.

const storageKey = (folderId) => `gallery.position.${folderId}`;

// { id, index, total } or null
export function readReviewPosition(folderId) {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey(folderId)));
    return saved && Number.isInteger(saved.id) && Number.isInteger(saved.index) ? saved : null;
  } catch {
    return null;
  }
}

export function saveReviewPosition(folderId, position) {
  try {
    localStorage.setItem(storageKey(folderId), JSON.stringify(position));
  } catch {
    // private mode or storage full: the gallery works the same, it just won't resume
  }
}
