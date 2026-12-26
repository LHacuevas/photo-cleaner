import axios from 'axios';

const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000/api';

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Folders API
export const foldersAPI = {
  scan: (path, recursive = false) => api.post('/folders/scan', { path, recursive }),
  getStats: (folderId) => api.get(`/folders/stats/${folderId}`),
  list: () => api.get('/folders/list'),
  // Take a project off the list; scanning its folder again brings it back with its marks
  hide: (folderId) => api.post(`/folders/hide/${folderId}`),
  // Photos copied into its folder since the last scan, and the scan that adds them
  newPhotos: (folderId) => api.get(`/folders/new-photos/${folderId}`),
  rescan: (folderId) => api.post(`/folders/rescan/${folderId}`),
  // Bytes of its originals, videos, web versions... It goes through the whole folder
  sizes: (folderId) => api.get(`/folders/sizes/${folderId}`),
  // Without a path: shortcuts (Pictures, Desktop...) and drives
  browse: (path = null) => api.get('/folders/browse', { params: path ? { path } : {} }),
};

// Photos API
export const photosAPI = {
  list: (folderId, params = {}) => 
    api.get(`/photos/list/${folderId}`, { params }),
  get: (photoId) => api.get(`/photos/get/${photoId}`),
  // `version` (the photo's phash, which changes on rotate/flip) keeps the browser from
  // showing a cached copy with the old orientation
  getFile: (photoId, thumb = false, preferWeb = false, version = null) => {
    const params = new URLSearchParams({ thumb: String(thumb) });
    if (preferWeb) {
      params.set('prefer_web', 'true');
    }
    if (version) {
      params.set('v', version);
    }
    return `${API_BASE_URL}/photos/file/${photoId}?${params.toString()}`;
  },
  toggleFavorite: (photoId) => api.post(`/photos/favorite/${photoId}`),
  delete: (photoId) => api.post(`/photos/delete/${photoId}`),
  restore: (photoId) => api.post(`/photos/restore/${photoId}`),
  // For when the page is closing: a keepalive request outlives the tab, axios does not
  deleteOnPageHide: (photoId) =>
    fetch(`${API_BASE_URL}/photos/delete/${photoId}`, { method: 'POST', keepalive: true }),
  generateThumbs: (folderId) => api.post(`/photos/generate-thumbs/${folderId}`),
  generateWeb: (folderId, mode = 'web') => 
    api.post(`/photos/generate-web/${folderId}`, null, { params: { mode } }),
  generateThumbsAsync: (folderId) => api.post(`/photos/generate-thumbs-async/${folderId}`),
  generateWebAsync: (folderId, mode = 'web') => 
    api.post(`/photos/generate-web-async/${folderId}`, null, { params: { mode } }),
  batchOperation: (operation, photoIds) =>
    api.post(`/photos/batch-operation`, { operation, photo_ids: photoIds }),
  getTaskStatus: (taskId) => api.get(`/photos/tasks/${taskId}`),
  listTasks: () => api.get(`/photos/tasks`),
  rotate: (photoId, degrees = 90) => 
    api.post(`/photos/rotate/${photoId}`, null, { params: { degrees } }),
  flip: (photoId, direction = 'horizontal') => 
    api.post(`/photos/flip/${photoId}`, null, { params: { direction } }),
};

// Similar photos API
export const similarAPI = {
  analyze: (folderId) => api.post(`/similar/analyze/${folderId}`),
  // mode: 'similar' (nearly the same picture) or 'scene' (taken one right after another)
  group: (folderId, mode) => 
    api.post(`/similar/group/${folderId}`, null, { params: { mode } }),
  // The groups still to review, with their photos (but not the size of their web versions: getGroup)
  getPendingGroups: (folderId, mode) => 
    api.get(`/similar/groups/${folderId}`, { params: { mode, only_unreviewed: true, include_photos: true } }),
  getGroup: (groupId) => api.get(`/similar/group/${groupId}`),
  selectBest: (groupId, photoId, deleteOthers = false) => 
    api.post(`/similar/group/${groupId}/select/${photoId}`, null, { params: { delete_others: deleteOthers } }),
  skipGroup: (groupId) => api.post(`/similar/group/${groupId}/skip`),
  skipGroupOnPageHide: (groupId) =>
    fetch(`${API_BASE_URL}/similar/group/${groupId}/skip`, { method: 'POST', keepalive: true }),
};

// Metadata API
export const metadataAPI = {
  search: (filters) => api.post('/metadata/search', filters),
  getCameras: (folderId) => api.get(`/metadata/cameras/${folderId}`),
  getDateRange: (folderId) => api.get(`/metadata/date-range/${folderId}`),
  getStats: (folderId) => api.get(`/metadata/stats/${folderId}`),
  getByMonth: (folderId) => api.get(`/metadata/by-month/${folderId}`),
  getGPSLocations: (folderId) => api.get(`/metadata/gps-map/${folderId}`),
};

export default api;

// Human-readable message from a failed API call (backend `detail`/`message`), or the fallback
export function apiErrorMessage(error, fallback) {
  if (error?.request && !error.response) {
    // No HTTP answer at all ("Network Error"): the backend is not running or not reachable
    return `No se puede conectar con el backend (${API_BASE_URL}). Comprueba que está en marcha: start.bat lo abre en su propia ventana.`;
  }
  const data = error?.response?.data;
  return (typeof data?.detail === 'string' && data.detail) || data?.message || fallback;
}

// Place name search (proxied by the backend to OpenStreetMap Nominatim)
export const geoAPI = {
  searchPlaces: (query) => api.get('/geo/search', { params: { q: query } }),
};

// Archive catalog: the backup disks folder by folder, and the user's review marks
export const catalogAPI = {
  // refresh: look at the drives again now (otherwise the answer can be a few seconds old)
  volumes: (refresh = false) => api.get('/catalog/volumes', { params: refresh ? { refresh } : {} }),
  folders: (volume) => api.get('/catalog/folders', { params: { volume } }),
  // kind: 'photo' | 'video' | 'other' to count only those files of A (undefined: all)
  compare: (a, b, kind) => api.get('/catalog/compare', { params: { a, b, kind } }),
  // Writing to the disks: preview, copy (a background task), rename a folder, validate a pair
  // kind (here and in repair): only photos, videos or other files; undefined: all
  copyPlan: (source, targets, path, conflicts = false, kind = undefined) =>
    api.post('/catalog/copy/plan', { source, targets, path, conflicts, kind }),
  copyRun: (source, targets, path, conflicts = false, kind = undefined) =>
    api.post('/catalog/copy/run', { source, targets, path, conflicts, kind }),
  cancelTask: (taskId) => api.post(`/photos/tasks/${taskId}/cancel`),
  // Sync: each target gets what it lacks of the sources (the first source sets where new folders go)
  syncPlan: (sources, targets, conflicts = false, favoritesOnly = []) => api.post('/catalog/sync/plan', {
    sources, targets, conflicts, favorites_only: favoritesOnly,
  }),
  syncRun: (sources, targets, conflicts = false, favoritesOnly = []) => api.post('/catalog/sync/run', {
    sources, targets, conflicts, favorites_only: favoritesOnly,
  }),
  // Send a project of the PC to the backup disks. targets: [{ volume, path? }]; both are background tasks
  projectPlan: (folderId, targets) => api.post('/catalog/project/plan', { folder_id: folderId, targets }),
  projectCheck: () => api.post('/catalog/project/check'),   // every project, for the cards; a background task too
  projectRun: (folderId, targets) => api.post('/catalog/project/run', { folder_id: folderId, targets }),
  // What was discarded in the project after sending it: to the trash of these connected disks too (background task)
  projectDiscard: (folderId, targets) => api.post('/catalog/project/discard', { folder_id: folderId, targets }),
  // What the disks already have of the project, to take it out of the project (background tasks). Not a discard:
  // the disks keep it. paths: inside the project; to restore, null is everything taken out
  projectInBackup: (folderId) => api.post('/catalog/project/in-backup', { folder_id: folderId }),
  removeInBackup: (folderId, paths) => api.post('/catalog/project/in-backup/remove', { folder_id: folderId, paths }),
  restoreInBackup: (folderId, paths = null) =>
    api.post('/catalog/project/in-backup/restore', { folder_id: folderId, paths }),
  // Repair the empty or damaged files of `disk` with the good copies `source` has
  repairPlan: (disk, source, path, setAside = false, kind = undefined) =>
    api.post('/catalog/repair/plan', { disk, source, path, set_aside: setAside, kind }),
  repairRun: (disk, source, path, setAside = false, kind = undefined) =>
    api.post('/catalog/repair/run', { disk, source, path, set_aside: setAside, kind }),
  rename: (volume, path, name) => api.post('/catalog/folders/rename', { volume, path, name }),
  validate: (a, b, path) => api.post('/catalog/compare/validate', { a, b, path }),
  // Show a folder (or a file, selected) of a connected disk in Windows Explorer
  open: (volume, path) => api.post('/catalog/open', { volume, path }),
  // recursive: also the files of its subfolders
  compareFiles: (a, b, path, everything = false, recursive = true, kind = undefined) =>
    api.get('/catalog/compare/files', { params: { a, b, path, everything, recursive, kind } }),
  review: (volume, path, reviewed = true, recursive = false) =>
    api.post('/catalog/folders/review', { volume, path, reviewed, recursive }),
  // Reducing videos: find the heavy ones, reduce them on the PC (a task), choose, put them on the disks (a task)
  videoCandidates: (volume, path) => api.get('/catalog/videos/candidates', { params: { volume, path } }),
  reduceVideos: (volume, path, shas) => api.post('/catalog/videos/reduce', { volume, path, shas }),
  videosOverview: () => api.get('/catalog/videos/overview'),
  decideVideo: (sha256, keep) => api.post('/catalog/videos/decide', { sha256, keep }),
  acceptAllVideos: () => api.post('/catalog/videos/accept-all'),
  applyVideos: () => api.post('/catalog/videos/apply'),
  reencodeVideos: () => api.post('/catalog/videos/reencode'),
  // The same for the videos of a project of the PC, before sending it: the choice is applied at once
  projectVideos: (folderId) => api.get(`/catalog/project/${folderId}/videos`),
  projectVideoCandidates: (folderId) => api.get(`/catalog/project/${folderId}/videos/candidates`),
  reduceProjectVideos: (folderId, shas) => api.post('/catalog/project/videos/reduce', { folder_id: folderId, shas }),
  keepProjectVideos: (folderId, shas) => api.post('/catalog/project/videos/keep', { folder_id: folderId, shas }),
  offerProjectVideoAgain: (folderId, sha256) =>
    api.post('/catalog/project/videos/offer-again', { folder_id: folderId, sha256 }),
  decideProjectVideo: (folderId, sha256, keep) =>
    api.post('/catalog/project/videos/decide', { folder_id: folderId, sha256, keep }),
  // Favorites: marks on the content, so they hold on every disk
  folderFiles: (volume, path, recursive = false) =>
    api.get('/catalog/folder/files', { params: { volume, path, recursive } }),
  nextPendingFolder: (volume, after = undefined) =>
    api.get('/catalog/favorites/next-pending', { params: { volume, after } }),
  setFavorites: (assetIds, favorite) => api.post('/catalog/favorites', { asset_ids: assetIds, favorite }),
  reviewFavorites: (volume, path, reviewed, recursive = false) =>
    api.post('/catalog/folders/favorites-reviewed', { volume, path, reviewed, recursive }),
  // Discarding and minimizing: decided in the catalog, applied later on every disk
  discard: (assetIds, discarded) => api.post('/catalog/discard', { asset_ids: assetIds, discarded }),
  // Closing the tab cancels axios requests; a keepalive fetch without a body (no CORS preflight) still arrives
  discardOnPageHide: (assetIds) => fetch(
    `${API_BASE_URL}/catalog/discard/on-page-hide?${new URLSearchParams({ asset_ids: assetIds.join(',') })}`,
    { method: 'POST', keepalive: true },
  ),
  minimizePreview: (volume, path, recursive = false) =>
    api.post('/catalog/folder/minimize/preview', { volume, path, recursive }),
  minimize: (volume, path, recursive = false) => api.post('/catalog/folder/minimize', { volume, path, recursive }),
  unminimize: (volume, path, recursive = false) =>
    api.post('/catalog/folder/unminimize', { volume, path, recursive }),
  changes: () => api.get('/catalog/changes'),
  applyChanges: () => api.post('/catalog/changes/apply'),
  // Freeing space: identical copies inside a disk, and the trash
  duplicates: (volume, path = '') => api.get('/catalog/duplicates', { params: { volume, path } }),
  removeDuplicates: (volume, choices) => api.post('/catalog/duplicates/remove', { volume, choices }),
  trash: () => api.get('/catalog/trash'),
  emptyTrash: (volume) => api.post('/catalog/trash/empty', { volume }),
  gone: (volume) => api.get('/catalog/gone', { params: { volume } }),
  forgetGone: (volume, paths) => api.post('/catalog/gone/forget', { volume, paths }),
  // Albums from the favorites
  searchFavorites: (filters) => api.get('/catalog/favorites/search', { params: filters }),
  exportAlbum: (assetIds, destination, byDate = true) => api.post('/catalog/album/export', {
    asset_ids: assetIds, destination, by_date: byDate,
  }),
  // Rescuing damaged photos
  rescue: (volume, path = '') => api.get('/catalog/rescue', { params: { volume, path, recursive: true } }),
  rescueRun: (volume, path = '') => api.post('/catalog/rescue/run', { volume, path, recursive: true }),
  rescueChoose: (shas, keep) => api.post('/catalog/rescue/choose', { shas, keep }),
};

// Catalog pictures: the thumbnail is in the PC's central cache (works with the disks unplugged);
// the original is read from its disk, so only while that disk is connected
export const catalogImages = {
  thumb: (sha256) => `${API_BASE_URL}/catalog/thumb/${sha256}`,
  original: (volume, path) =>
    `${API_BASE_URL}/catalog/original?${new URLSearchParams({ volume, path }).toString()}`,
  projectFile: (folderId, path) =>
    `${API_BASE_URL}/catalog/project/${folderId}/file?${new URLSearchParams({ path }).toString()}`,
  projectVideo: (folderId, sha256) => `${API_BASE_URL}/catalog/project/${folderId}/videos/original/${sha256}`,
  // The reduced version (on the PC) of the video whose content is `sha256`
  reducedVideo: (sha256) => `${API_BASE_URL}/catalog/videos/reduced/${sha256}`,
  // What was rescued (on the PC) of the damaged photo whose content is `sha256`
  rescued: (sha256) => `${API_BASE_URL}/catalog/rescue/file/${sha256}`,
};
