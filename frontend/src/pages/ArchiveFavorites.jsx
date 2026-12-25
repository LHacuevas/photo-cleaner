import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowLeft, BookImage, FolderOpen, ImageOff, MapPin, PlayCircle, Search, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages, geoAPI } from '../services/api';
import { useToast } from '../components/Toast';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import './Archive.css';
import './ArchiveCompare.css';
import './ArchiveFolder.css';
import './ArchiveTools.css';

function size(bytes) {
  return formatFileSize(bytes) === 'N/A' ? '0 B' : formatFileSize(bytes);
}

function Thumb({ sha }) {
  const [failed, setFailed] = useState(false);
  return failed ? <ImageOff size={28} className="archive-muted" /> : (
    <img src={catalogImages.thumb(sha)} alt="" loading="lazy" onError={() => setFailed(true)} />
  );
}

function folderName(text) {
  return text.trim().replace(/[<>:"/\\|?*]/g, '').slice(0, 80);
}

// Albums: the favorites of every disk, found by date, place, camera and folder, copied to a folder of the PC
function ArchiveFavorites() {
  const navigate = useNavigate();
  const toast = useToast();
  const [filters, setFilters] = useState({ date_from: '', date_to: '', camera: '', folder: '', kind: '' });
  const [place, setPlace] = useState(null);           // {name, bbox}
  const [placeText, setPlaceText] = useState('');
  const [placeResults, setPlaceResults] = useState(null);
  const [data, setData] = useState(null);
  const [unselected, setUnselected] = useState(new Set());
  const [destination, setDestination] = useState('');
  const [byDate, setByDate] = useState(true);
  const exportTask = useBackgroundTask();

  const search = useCallback(async () => {
    const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => v));
    if (params.date_to) {
      params.date_to = `${params.date_to}T23:59:59`;
    }
    if (place) {
      Object.assign(params, place.bbox);
    }
    try {
      const response = await catalogAPI.searchFavorites(params);
      setData(response.data);
      setUnselected(new Set());
      setDestination((current) => current || `${response.data.default_folder}\\`);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot search the favorites'));
    }
  }, [filters, place, toast]);

  useEffect(() => { search(); }, [search]);

  const findPlace = async () => {
    if (placeText.trim().length < 2) {
      return;
    }
    try {
      const response = await geoAPI.searchPlaces(placeText.trim());
      setPlaceResults(response.data.places);
      if (!response.data.places.length) {
        toast.info('No place found with that name');
      }
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Place search is unavailable'));
    }
  };

  const exportStatus = exportTask.status;
  const exportResult = exportTask.result;
  useEffect(() => {
    if (exportStatus === 'completed' && exportResult) {
      const r = exportResult;
      const message = `${r.copied.toLocaleString()} copied to ${r.folder} (${size(r.bytes)})`
        + (r.not_connected_count ? `; ${r.not_connected_count} are on disks not connected (connect them and export again: nothing is copied twice)` : '');
      if (r.error_count) {
        toast.error(`${message}; ${r.error_count} failed: ${r.errors[0]?.path}: ${r.errors[0]?.error}`);
      } else {
        toast.success(message);
      }
    } else if (exportStatus === 'failed') {
      toast.error(exportTask.error || 'Could not export the album');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [exportStatus, exportResult]);

  const favorites = useMemo(() => data?.favorites || [], [data]);
  const chosen = favorites.filter((f) => !unselected.has(f.asset_id));
  const chosenBytes = chosen.reduce((sum, f) => sum + f.size, 0);

  const toggle = (id) => setUnselected((current) => {
    const next = new Set(current);
    if (next.has(id)) {
      next.delete(id);
    } else {
      next.add(id);
    }
    return next;
  });

  const exportAlbum = async () => {
    try {
      const response = await catalogAPI.exportAlbum(chosen.map((f) => f.asset_id), destination.trim(), byDate);
      exportTask.setTaskId(response.data.task_id);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot export the album'));
    }
  };

  const set = (key) => (e) => setFilters((current) => ({ ...current, [key]: e.target.value }));
  const suggestName = () => {
    const base = data?.default_folder || '';
    const name = folderName(place?.name.split(',')[0] || filters.folder || filters.date_from.slice(0, 4) || 'Album');
    setDestination(`${base}\\${name}`);
  };

  return (
    <div className="archive-page">
      <div className="header">
        <div className="archive-title">
          <button type="button" className="btn btn-secondary archive-back" onClick={() => navigate('/archive')}>
            <ArrowLeft size={18} />
          </button>
          <h1>Album from the favorites</h1>
        </div>
      </div>

      <div className="archive-content">
        <div className="album-filters">
          <label>From<input className="input" type="date" value={filters.date_from} onChange={set('date_from')} /></label>
          <label>To<input className="input" type="date" value={filters.date_to} onChange={set('date_to')} /></label>
          <label>
            Camera
            <select className="input" value={filters.camera} onChange={set('camera')}>
              <option value="">Any</option>
              {(data?.cameras || []).map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <label>
            Kind
            <select className="input" value={filters.kind} onChange={set('kind')}>
              <option value="">Photos and videos</option>
              <option value="photo">Photos</option>
              <option value="video">Videos</option>
            </select>
          </label>
          <label>
            Folder contains
            <input className="input" placeholder="e.g. Roma" value={filters.folder} onChange={set('folder')} />
          </label>
          <label>
            Place (photos with GPS)
            {place ? (
              <span className="album-place">
                <span className="archive-chip active"><MapPin size={14} /> {place.name.split(',').slice(0, 2).join(',')}</span>
                <button type="button" className="archive-chip" onClick={() => setPlace(null)} aria-label="Any place"><X size={14} /></button>
              </span>
            ) : (
              <span className="album-place">
                <input
                  className="input"
                  placeholder="e.g. Lisboa"
                  value={placeText}
                  onChange={(e) => setPlaceText(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && findPlace()}
                />
                <button type="button" className="btn btn-secondary" onClick={findPlace} title="Search the place (OpenStreetMap)">
                  <Search size={16} />
                </button>
              </span>
            )}
          </label>
        </div>
        {placeResults && !place && placeResults.length > 0 && (
          <div className="archive-controls">
            {placeResults.map((p) => (
              <button
                key={`${p.latitude},${p.longitude}`}
                type="button"
                className="archive-chip"
                onClick={() => { setPlace(p); setPlaceResults(null); }}
              >
                <MapPin size={14} /> {p.name}
              </button>
            ))}
          </div>
        )}

        {!data && <div className="gallery-loading"><div className="spinner"></div></div>}
        {data && (
          <div className="archive-toolbar">
            <span>
              {data.total.toLocaleString()} favorites found
              {data.total > favorites.length && ` (the first ${favorites.length.toLocaleString()})`}
              {' · '}{chosen.length.toLocaleString()} chosen ({size(chosenBytes)}) · click a photo to leave it out
            </span>
            <div className="archive-controls">
              <button type="button" className="archive-chip" onClick={() => setUnselected(new Set())}>Choose all</button>
              <button type="button" className="archive-chip" onClick={() => setUnselected(new Set(favorites.map((f) => f.asset_id)))}>
                Choose none
              </button>
            </div>
          </div>
        )}
        {data && data.total === 0 && (
          <p className="archive-muted">
            No favorites match. Mark them while looking at a folder (Archive catalog → Look for favorites).
          </p>
        )}

        {chosen.length > 0 && (
          <div className="album-export">
            <BookImage size={18} />
            <input
              className="input"
              value={destination}
              onChange={(e) => setDestination(e.target.value)}
              aria-label="Folder of the album on the PC"
              title="Folder of the PC where the album is copied (created if it does not exist)"
            />
            <button type="button" className="archive-chip" onClick={suggestName} title="Name the folder after the search">
              <FolderOpen size={14} /> name it
            </button>
            <label className="archive-check" title="«2019-05-03 10-22-11 IMG_123.jpg»: sorted by the date taken in any program">
              <input type="checkbox" checked={byDate} onChange={(e) => setByDate(e.target.checked)} />
              names start with the date
            </label>
            <button type="button" className="btn btn-primary" disabled={exportTask.isRunning} onClick={exportAlbum}>
              {exportTask.isRunning ? `Copying… ${exportTask.progress}%` : `Copy ${chosen.length.toLocaleString()} to the album`}
            </button>
            <span className="archive-muted">
              Each one is copied from a connected disk (the largest version) and checked; the disks are only read.
            </span>
          </div>
        )}

        <div className="compare-grid folder-grid">
          {favorites.map((f) => (
            <div
              key={f.asset_id}
              role="button"
              tabIndex={0}
              className={`compare-card folder-card is-favorite${unselected.has(f.asset_id) ? ' is-unselected' : ''}`}
              onClick={() => toggle(f.asset_id)}
              onKeyDown={(e) => e.key === ' ' && toggle(f.asset_id)}
              title={f.places.map(([disk, path]) => `${disk}: ${path}`).join('\n')}
            >
              <div className="compare-thumb">
                <Thumb sha={f.sha256} />
                <input
                  type="checkbox"
                  className="tools-card-check"
                  checked={!unselected.has(f.asset_id)}
                  onChange={() => toggle(f.asset_id)}
                  onClick={(e) => e.stopPropagation()}
                  aria-label="In the album"
                />
                {f.kind === 'video' && <span className="compare-video-badge"><PlayCircle size={16} /></span>}
              </div>
              <div className="compare-card-name">{f.places[0][1].split('/').pop()}</div>
              <div className="archive-muted">
                {f.date_taken ? new Date(f.date_taken).toLocaleDateString() : 'no date'}
                {f.camera && ` · ${f.camera}`}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export default ArchiveFavorites;
