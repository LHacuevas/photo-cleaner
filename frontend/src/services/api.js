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
  group: (folderId, threshold = 5) => 
    api.post(`/similar/group/${folderId}`, null, { params: { threshold } }),
  getGroups: (folderId, onlyUnreviewed = false) => 
    api.get(`/similar/groups/${folderId}`, { params: { only_unreviewed: onlyUnreviewed } }),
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
    return `Cannot connect to the backend (${API_BASE_URL}). Make sure it is running: start.bat opens it in its own window.`;
  }
  const data = error?.response?.data;
  return (typeof data?.detail === 'string' && data.detail) || data?.message || fallback;
}

// Place name search (proxied by the backend to OpenStreetMap Nominatim)
export const geoAPI = {
  searchPlaces: (query) => api.get('/geo/search', { params: { q: query } }),
};
