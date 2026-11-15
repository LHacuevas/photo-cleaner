import { useCallback, useEffect, useState } from 'react';
import { ArrowUp, Folder, HardDrive, Image, Loader, X } from 'lucide-react';
import { apiErrorMessage, foldersAPI } from '../services/api';
import './FolderBrowser.css';

/**
 * Folder picker backed by the API: a web page cannot get a full path from the
 * OS folder dialog, so the backend lists the folders on this machine.
 */
function FolderBrowser({ initialPath, onSelect, onClose }) {
  const [listing, setListing] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // `fallbackToRoots`: when the path cannot be opened, show the start list (with the error)
  const open = useCallback(async (path, fallbackToRoots = false) => {
    setLoading(true);
    setError(null);
    try {
      setListing((await foldersAPI.browse(path)).data);
    } catch (err) {
      setError(apiErrorMessage(err, 'Cannot open this folder'));
      if (fallbackToRoots && path) {
        try {
          setListing((await foldersAPI.browse()).data);
        } catch {
          // keep the first error message
        }
      }
    } finally {
      setLoading(false);
    }
  }, []);

  // Start where the typed path points, if it is a folder
  useEffect(() => {
    open(initialPath?.trim().replace(/^"|"$/g, '') || null, true);
  }, [open, initialPath]);

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const atRoots = listing && listing.path === null;
  const entries = atRoots ? listing.roots : listing?.folders ?? [];

  return (
    <div className="folder-browser-overlay" onClick={onClose}>
      <div className="folder-browser" role="dialog" aria-label="Choose a folder" onClick={(e) => e.stopPropagation()}>
        <div className="folder-browser-header">
          <h3>Choose a folder</h3>
          <button className="folder-browser-close" onClick={onClose} aria-label="Close">
            <X size={20} />
          </button>
        </div>

        <div className="folder-browser-path">
          <button
            className="btn btn-secondary"
            onClick={() => open(listing?.parent)}
            disabled={loading || atRoots}
            title="Up one level"
          >
            <ArrowUp size={16} />
          </button>
          <span title={listing?.path || ''}>{atRoots ? 'This computer' : listing?.path}</span>
        </div>

        {error && <div className="folder-browser-error">{error}</div>}

        <div className="folder-browser-list">
          {loading ? (
            <div className="folder-browser-empty">
              <Loader className="animate-spin" size={20} />
            </div>
          ) : entries.length === 0 ? (
            <div className="folder-browser-empty">No subfolders</div>
          ) : (
            entries.map((entry) => (
              <button key={entry.path} className="folder-browser-item" onClick={() => open(entry.path)}>
                {atRoots && /^[A-Za-z]:\\?$|^\/$/.test(entry.name) ? <HardDrive size={18} /> : <Folder size={18} />}
                <span>{entry.name}</span>
                {atRoots && entry.name !== entry.path && <small>{entry.path}</small>}
              </button>
            ))
          )}
        </div>

        <div className="folder-browser-footer">
          <span className="folder-browser-count">
            {!atRoots && listing && (
              <>
                <Image size={16} />
                {listing.image_count} photos in this folder
              </>
            )}
          </span>
          <button className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button className="btn btn-primary" onClick={() => onSelect(listing.path)} disabled={loading || atRoots || !listing}>
            Select this folder
          </button>
        </div>
      </div>
    </div>
  );
}

export default FolderBrowser;
