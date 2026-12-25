import { formatFileSize } from './format';

export function size(bytes) {
  return bytes ? formatFileSize(bytes) : '0 B';
}

export function duration(seconds) {
  if (!seconds) {
    return '—';
  }
  const s = Math.round(seconds);
  if (s >= 3600) {
    return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
  }
  return s >= 60 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` : `${s} s`;
}

// Sent or received by WhatsApp: already compressed by it, reducing them again gains little
export const isWhatsApp = (path) => /whatsapp/i.test(path) || /(^|\/)VID-\d{8}-WA\d+/i.test(path);

export function resolution(width, height) {
  const side = Math.max(width || 0, height || 0);
  if (side >= 3000) return '4K';
  if (side >= 1900) return '1080p';
  if (side >= 1200) return '720p';
  return side ? `${Math.min(width, height)}p` : '—';
}
