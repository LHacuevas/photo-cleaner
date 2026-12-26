import { useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, ImageOff, X } from 'lucide-react';
import { catalogImages } from '../services/api';
import { formatFileSize, isVideoPath } from '../utils/format';
import OpenInExplorer from './OpenInExplorer';
import './CatalogPhotoCompare.css';

// One side of the comparison: the full photo when its disk is connected, else the central thumbnail.
// Mounted again (key) for every photo, so the fallbacks start over.
export function Side({ title, volume, connected, path, sha256, size, emptyText }) {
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
            {video ? 'Este vídeo no tiene miniatura (conecta su disco para hacerla)' : 'Sin imagen (el archivo está dañado)'}
          </span>
        )}
      </div>
      <div className="photo-side-meta">
        <div className="photo-path-row">
          <div className="photo-path" title={path}>{path}</div>
          <OpenInExplorer volume={volume} path={path} connected={connected} label="Mostrar en la carpeta" />
        </div>
        <div className="archive-muted">
          {size != null ? formatFileSize(size) : ''}
          {useThumb && (connected
            ? ` · miniatura (el navegador no puede ${video ? 'reproducir' : 'mostrar'} este formato)`
            : ` · miniatura: conecta «${volume}» para verla a tamaño completo`)}
        </div>
      </div>
    </div>
  );
}

const SITUATION_TEXT = {
  both: 'El mismo contenido en los dos discos',
  only: 'Solo en este disco',
  empty: 'Archivo vacío (0 bytes)',
  damaged: 'La foto no se abre',
  unreadable: 'El archivo no se puede leer',
  gone: 'Desaparecido desde el último escaneo',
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
            {otherIsVersion && <span> · {nameB} tiene otra versión de esta foto</span>}
            {file.duplicate && <span className="archive-muted"> · repetida en {nameA}</span>}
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
            <button type="button" className="archive-chip" onClick={onClose} aria-label="Cerrar"><X size={16} /></button>
          </div>
        </div>
        <div className="photo-compare-sides">
          <Side
            key={`a:${file.rel_path}`}
            title={`En ${nameA}`}
            volume={nameA}
            connected={connected[nameA]}
            path={file.rel_path}
            sha256={file.sha256}
            size={file.size}
          />
          <Side
            key={`b:${file.rel_path}`}
            title={otherIsVersion ? `En ${nameB} (otra versión)` : `En ${nameB}`}
            volume={nameB}
            connected={connected[nameB]}
            path={file.other_path}
            sha256={file.other_sha256}
            size={file.other_size}
            emptyText={`No está en ${nameB}`}
          />
        </div>
      </div>
    </div>
  );
}

export default CatalogPhotoCompare;
