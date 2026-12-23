export function formatFileSize(bytes) {
  if (!bytes) {
    return 'N/A';
  }

  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const exponent = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1
  );
  const value = bytes / (1024 ** exponent);
  return `${value.toFixed(value >= 10 || exponent === 0 ? 0 : 1)} ${units[exponent]}`;
}

// Same list as VIDEO_EXTENSIONS in backend/utils/catalog.py
const VIDEO_EXTENSIONS = /\.(mp4|mov|m4v|avi|mkv|3gp|mts|m2ts|wmv|mpg|mpeg|webm)$/i;

export const isVideoPath = (path) => VIDEO_EXTENSIONS.test(path || '');
