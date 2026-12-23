import { useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, ImageOff, X } from 'lucide-react';
import { catalogImages } from '../services/api';
import { formatFileSize, isVideoPath } from '../utils/format';
import OpenInExplorer from './OpenInExplorer';
import './CatalogPhotoCompare.css';

// One side of the comparison: the full photo when its disk is connected, else the central thumbnail.
// Mounted again (key) for every photo, so the fallbacks start over.
function Side({ title, volume, connected, path, sha256, size, emptyText }) {
  const [failed, setFailed] = useState(false);
  const [useThumb, setUseThumb] = useState(!connected);

  if (!path) {
    return (
      <div className="photo-side">
        <div className="photo-side-title">{title}</div>
        <div className="photo-frame empty"><ImageOff size={40} /><span>{emptyText}</span></div>
      </div>
    );
  }
  const video = isVideoPath(path);
  const thumb = sha256 ? catalogImages.thumb(sha256) : null;
  const src = useThumb ? thumb : catalogImages.original(volume, path);
  return (
    <div className="photo-side">
      <div className="photo-side-title">{title}</div>
      <div className="photo-frame">
        {src && !failed && video && !useThumb ? (
          // Played from its disk; a format the browser cannot play falls back to its thumbnail
          <video src={src} poster={thumb || undefined} controls preload="metadata" onError={() => setUseThumb(true)} />
        ) : src && !failed ? (
          <img
            src={src}
            alt={path}
            onError={() => (useThumb ? setFailed(true) : setUseThumb(true))}
          />
        ) : (
          <span className="archive-muted">
            <ImageOff size={40} /><br />
            {video ? 'No thumbnail of this video (connect its disk to make it)' : 'No picture (the file is damaged)'}
          </span>
        )}
      </div>
      <div className="photo-side-meta">
        <div className="photo-path-row">
          <div className="photo-path" title={path}>{path}</div>
          <OpenInExplorer volume={volume} path={path} connected={connected} label="Show in folder" />
        </div>
        <div className="archive-muted">
          {size != null ? formatFileSize(size) : ''}
          {useThumb && (connected
            ? ` · thumbnail (the browser cannot ${video ? 'play' : 'show'} this format)`
            : ` · thumbnail: connect «${volume}» to see it full size`)}
        </div>
      </div>
    </div>
  );
}

const SITUATION_TEXT = {
  both: 'Same content on both disks',
  only: 'Only on this disk',
  empty: 'Empty file (0 bytes)',
  damaged: 'The photo does not open',
  unreadable: 'The file cannot be read',
  gone: 'Gone since the last scan',
};

function CatalogPhotoCompare({ files, index, nameA, nameB, connected, onIndex, onClose }) {
  const file = files[index];

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        onClose();
      } else if (e.key === 'ArrowLeft' && index > 0) {
        onIndex(index - 1);
      } else if (e.key === 'ArrowRight' && index < files.length - 1) {
        onIndex(index + 1);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [index, files.length, onIndex, onClose]);

  if (!file) {
    return null;
  }
  const otherIsVersion = file.situation === 'only' && file.other_path;
  return (
    <div className="photo-compare-backdrop" onClick={onClose} role="dialog" aria-modal="true">
      <div className="photo-compare" onClick={(e) => e.stopPropagation()}>
        <div className="photo-compare-head">
          <div>
            <strong>{SITUATION_TEXT[file.situation]}</strong>
            {otherIsVersion && <span> · {nameB} has another version of this photo</span>}
            {file.duplicate && <span className="archive-muted"> · repeated on {nameA}</span>}
            {file.note && <div className="archive-muted photo-note">{file.note}</div>}
          </div>
          <div className="photo-compare-nav">
            <span className="archive-muted">{index + 1} / {files.length}</span>
            <button type="button" className="archive-chip" disabled={index === 0} onClick={() => onIndex(index - 1)}>
              <ChevronLeft size={16} />
            </button>
            <button
              type="button"
              className="archive-chip"
              disabled={index === files.length - 1}
              onClick={() => onIndex(index + 1)}
            >
              <ChevronRight size={16} />
            </button>
            <button type="button" className="archive-chip" onClick={onClose} aria-label="Close"><X size={16} /></button>
          </div>
        </div>
        <div className="photo-compare-sides">
          <Side
            key={`a:${file.rel_path}`}
            title={`On ${nameA}`}
            volume={nameA}
            connected={connected[nameA]}
            path={file.rel_path}
            sha256={file.sha256}
            size={file.size}
          />
          <Side
            key={`b:${file.rel_path}`}
            title={otherIsVersion ? `On ${nameB} (another version)` : `On ${nameB}`}
            volume={nameB}
            connected={connected[nameB]}
            path={file.other_path}
            sha256={file.other_sha256}
            size={file.other_size}
            emptyText={`Not on ${nameB}`}
          />
        </div>
      </div>
    </div>
  );
}

export default CatalogPhotoCompare;
