import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Copy as CopyIcon, FileX, ImageOff, Star, Trash2 } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { useToast } from '../components/Toast';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import './Archive.css';
import './ArchiveTools.css';

const PAGE = 60;

function size(bytes) {
  return formatFileSize(bytes) === 'N/A' ? '0 B' : formatFileSize(bytes);
}

function SampleThumb({ sha }) {
  const [failed, setFailed] = useState(false);
  return failed ? <ImageOff size={20} className="archive-muted" /> : (
    <img src={catalogImages.thumb(sha)} alt="" loading="lazy" onError={() => setFailed(true)} />
  );
}

// What the trash folders of each disk hold, and the button to delete for good what can go
function TrashCards({ trash, emptying, progress, onEmpty }) {
  const disks = Object.entries(trash || {});
  return (
    <section className="tools-section">
      <h2><Trash2 size={18} /> Trash of each disk</h2>
      <p className="archive-muted">
        What you discard, the originals replaced by a smaller version and the extra identical copies are moved to
        {' '}<code>_papelera</code> and <code>_originales_reemplazados</code> on each disk, never deleted on the spot.
        Here they are deleted for good, but only what is safe: an identical copy is still on that disk, or the
        decision is already applied on every disk (and a smaller version that replaced an original is on at least
        two disks). Anything else found there is left alone. Damaged files set aside (<code>_dañados</code>) are never
        deleted from here.
      </p>
      {trash && disks.length === 0 && <p className="archive-muted">The trash of every disk is empty.</p>}
      <div className="tools-cards">
        {disks.map(([name, t]) => (
          <div key={name} className="tools-card">
            <strong>{name}{t.connected ? '' : ' (not connected)'}</strong>
            <span>{t.files.toLocaleString()} files, {size(t.bytes)}</span>
            <span>Can be deleted now: <strong>{t.can_go.toLocaleString()}</strong> ({size(t.can_go_bytes)})</span>
            {t.waiting > 0 && (
              <span className="archive-muted">
                Wait: {t.waiting.toLocaleString()} ({size(t.waiting_bytes)})
                {Object.keys(t.waiting_on).length > 0 && ` · still in use on ${Object.entries(t.waiting_on)
                  .map(([disk, n]) => `${disk} (${n.toLocaleString()})`).join(', ')}: apply the changes there first`}
                {t.few_copies > 0 && ` · ${t.few_copies.toLocaleString()} whose smaller version is only on one disk: sync first`}
              </span>
            )}
            {t.unknown > 0 && (
              <span className="archive-muted">
                Left alone: {t.unknown.toLocaleString()} ({size(t.unknown_bytes)}) the catalog does not know why they are there
              </span>
            )}
            <button
              type="button"
              className="btn btn-secondary"
              disabled={!t.connected || !t.can_go || emptying}
              onClick={() => onEmpty(name, t)}
              title={t.connected ? 'Delete for good what can go' : `Connect «${name}»`}
            >
              <Trash2 size={16} /> {emptying ? `Deleting… ${progress}%` : `Delete ${t.can_go.toLocaleString()} for good`}
            </button>
          </div>
        ))}
      </div>
    </section>
  );
}

// What the disk no longer has since the last scans: forgotten by folders when it was deleted on purpose
function GoneSection({ volume, gone, onForget }) {
  if (!gone) {
    return null;
  }
  const forgetAll = gone.groups.map((g) => g.path);
  return (
    <section className="tools-section">
      <h2><FileX size={18} /> Gone from «{volume}»</h2>
      <p className="archive-muted">
        Files the last scan of this disk no longer found. The catalog keeps them (⚠ in Archive catalog) so that a photo
        lost by accident does not go unnoticed. If you deleted them on purpose, forget them here: the folders disappear
        from the catalog. Nothing is written on the disk. Scan the disk again first (catalog.py escanear) so the catalog
        knows what you deleted.
      </p>
      {gone.groups.length === 0 && <p className="archive-muted">Nothing is missing: the disk has everything the catalog says.</p>}
      {gone.groups.length > 1 && (
        <button type="button" className="btn btn-secondary" style={{ alignSelf: 'flex-start' }} onClick={() => onForget(forgetAll, gone)}>
          Forget all {gone.files.toLocaleString()} files gone
        </button>
      )}
      {gone.groups.map((g) => (
        <div key={g.path} className="dup-group">
          <div className="dup-folders">
            <strong>{g.path || '/'}</strong>
            <span className="archive-muted">
              {g.whole ? 'the whole folder is gone' : 'some of its own files are gone'} · e.g. {g.sample.slice(0, 3).join(', ')}
            </span>
            {g.lost > 0 && (
              <span className="dialog-warn-text">
                {g.lost.toLocaleString()} photos or videos were only here: no disk has them any more
              </span>
            )}
          </div>
          <div className="dup-side">
            <span>
              {g.files.toLocaleString()} files · {size(g.bytes)}
              {g.media > 0 && ` · ${g.media.toLocaleString()} photos or videos`}
            </span>
            <button type="button" className="btn btn-secondary" onClick={() => onForget([g.path], { groups: [g] })}>
              Forget
            </button>
          </div>
        </div>
      ))}
    </section>
  );
}

function DuplicateGroup({ group, choice, onChange, onRemove, busy, connected, done }) {
  const keep = choice.keep;
  return (
    <div className={`dup-group${done ? ' done' : ''}`}>
      <div className="dup-folders">
        {group.folders.length === 1 ? (
          <span>
            <strong>{group.folders[0] || '/'}</strong>: the same file under two names, the one without «(2)» or
            «copia» stays
          </span>
        ) : group.folders.map((folder) => (
          <label key={folder} className={folder === keep ? 'keep' : ''}>
            <input
              type="radio"
              name={`keep:${group.folders.join('|')}`}
              checked={folder === keep}
              disabled={done}
              onChange={() => onChange({ ...choice, keep: folder })}
            />
            <span>
              {folder || '/'} <span className="archive-muted">({group.own[folder]?.toLocaleString()} files)</span>
              {folder === keep && ' ← keeps them'}
              {folder === group.keep && folder !== keep && <span className="archive-muted"> (suggested)</span>}
            </span>
          </label>
        ))}
      </div>
      <div className="dup-side">
        <span>
          {group.files.toLocaleString()} identical files · <strong>{size(group.bytes)}</strong> to free
        </span>
        {group.folders.length > 1 && (
          <label className="archive-check" title="The folder they leave was a selection of the best ones: they stay as favorites">
            <input
              type="checkbox"
              checked={choice.favorites}
              disabled={done}
              onChange={(e) => onChange({ ...choice, favorites: e.target.checked })}
            />
            <Star size={14} /> mark them as favorites
          </label>
        )}
        <button
          type="button"
          className="btn btn-secondary"
          disabled={busy || done || !connected}
          onClick={onRemove}
          title={connected ? 'The other copies go to _papelera on this disk' : 'Connect the disk'}
        >
          {done ? 'Done' : group.folders.length > 1 ? 'Keep them there' : 'Keep one'}
        </button>
      </div>
      <div className="dup-sample">
        {group.sample.map((sha) => <SampleThumb key={sha} sha={sha} />)}
      </div>
    </div>
  );
}

// Freeing space: identical copies inside a disk (to its trash), and emptying the trash of each disk
function ArchiveCleanup() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const [volumes, setVolumes] = useState([]);
  const volume = searchParams.get('volume') || volumes[0]?.name;
  const [trash, setTrash] = useState(null);
  const [duplicates, setDuplicates] = useState(null);
  const [gone, setGone] = useState(null);
  const [choices, setChoices] = useState({});
  const [done, setDone] = useState(new Set());
  const [filter, setFilter] = useState('');
  const [shown, setShown] = useState(PAGE);
  const removeTask = useBackgroundTask();
  const emptyTask = useBackgroundTask();

  useEffect(() => {
    catalogAPI.volumes().then((response) => setVolumes(response.data)).catch(() => setVolumes([]));
  }, []);
  const connected = !!volumes.find((v) => v.name === volume)?.connected;

  const loadTrash = useCallback(() => {
    catalogAPI.trash().then((response) => setTrash(response.data))
      .catch((error) => toast.error(apiErrorMessage(error, 'Cannot read the trash of the disks')));
  }, [toast]);

  const loadDuplicates = useCallback(async () => {
    if (!volume) {
      return;
    }
    setDuplicates(null);
    try {
      const response = await catalogAPI.duplicates(volume);
      setDuplicates(response.data);
      setChoices(Object.fromEntries(response.data.groups.map((g) => [
        g.folders.join('|'), { folders: g.folders, keep: g.keep, favorites: g.favorites }])));
      setDone(new Set());
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot find the identical copies'));
    }
  }, [volume, toast]);

  const loadGone = useCallback(() => {
    if (volume) {
      catalogAPI.gone(volume).then((response) => setGone(response.data))
        .catch((error) => toast.error(apiErrorMessage(error, 'Cannot read what is gone from the disk')));
    }
  }, [volume, toast]);

  useEffect(() => { loadTrash(); }, [loadTrash]);
  useEffect(() => { setGone(null); loadGone(); }, [loadGone]);
  useEffect(() => { loadDuplicates(); }, [loadDuplicates]);

  const removeStatus = removeTask.status;
  const removeResult = removeTask.result;
  useEffect(() => {
    if (removeStatus === 'completed' && removeResult) {
      const r = removeResult;
      const message = `${r.moved.toLocaleString()} identical copies moved to _papelera (${size(r.bytes)})`
        + (r.favorites ? `, ${r.favorites} marked as favorites` : '');
      if (r.error_count) {
        toast.error(`${message}; ${r.error_count} not moved: ${r.errors[0]?.path}: ${r.errors[0]?.error}`);
      } else {
        toast.success(message);
      }
      loadTrash();
    } else if (removeStatus === 'failed') {
      toast.error(removeTask.error || 'Could not move the copies');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [removeStatus, removeResult]);

  const emptyStatus = emptyTask.status;
  const emptyResult = emptyTask.result;
  useEffect(() => {
    if (emptyStatus === 'completed' && emptyResult) {
      const r = emptyResult;
      const message = `${r.deleted.toLocaleString()} files deleted for good (${size(r.bytes)})`
        + (r.kept ? `, ${r.kept.toLocaleString()} kept` : '');
      if (r.error_count) {
        toast.error(`${message}; ${r.error_count} not deleted: ${r.errors[0]?.path}: ${r.errors[0]?.error}`);
      } else {
        toast.success(message);
      }
      loadTrash();
    } else if (emptyStatus === 'failed') {
      toast.error(emptyTask.error || 'Could not empty the trash');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [emptyStatus, emptyResult]);

  const groups = useMemo(() => {
    const text = filter.trim().toLowerCase();
    return (duplicates?.groups || []).filter((g) => !text || g.folders.some((f) => f.toLowerCase().includes(text)));
  }, [duplicates, filter]);
  const pending = groups.filter((g) => !done.has(g.folders.join('|')));
  const busy = removeTask.isRunning || emptyTask.isRunning;

  const remove = async (list) => {
    const chosen = list.map((g) => choices[g.folders.join('|')]);
    try {
      const response = await catalogAPI.removeDuplicates(volume, chosen);
      removeTask.setTaskId(response.data.task_id);
      setDone((current) => new Set([...current, ...list.map((g) => g.folders.join('|'))]));
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot move the copies'));
    }
  };

  const removeAll = () => {
    const bytes = pending.reduce((sum, g) => sum + g.bytes, 0);
    if (window.confirm(
      `Keep the files of the ${pending.length.toLocaleString()} groups ${filter ? 'shown ' : ''}where each one says, and `
      + `move the other copies (${size(bytes)}) to _papelera on «${volume}»?\n\n`
      + 'Look at the folders chosen first: the suggestion prefers the folder that is not named like a copy and holds '
      + 'more files. Nothing is deleted: you empty the trash afterwards.',
    )) {
      remove(pending);
    }
  };

  const forget = async (paths, which) => {
    const files = which.groups.reduce((sum, g) => sum + g.files, 0);
    const lost = which.groups.reduce((sum, g) => sum + g.lost, 0);
    if (!window.confirm(
      `Forget ${files.toLocaleString()} files that are no longer on «${volume}»?\n\n`
      + (lost ? `WARNING: ${lost.toLocaleString()} of them are photos or videos no disk has any more. If you did not `
        + 'mean to delete them, look for them before (Recycle Bin, other copies).\n\n' : '')
      + 'Only the catalog changes: they are not on the disk any more.',
    )) {
      return;
    }
    try {
      const result = (await catalogAPI.forgetGone(volume, paths)).data;
      toast.success(`${result.files.toLocaleString()} files forgotten (${size(result.bytes)})`);
      loadGone();
      loadDuplicates();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot forget them'));
    }
  };

  const emptyTrash = (name, t) => {
    if (window.confirm(
      `Delete for good ${t.can_go.toLocaleString()} files (${size(t.can_go_bytes)}) from the trash of «${name}»?\n\n`
      + 'Each one has an identical copy still on that disk, or your decision is applied on every disk. '
      + 'This cannot be undone.',
    )) {
      catalogAPI.emptyTrash(name)
        .then((response) => emptyTask.setTaskId(response.data.task_id))
        .catch((error) => toast.error(apiErrorMessage(error, 'Cannot empty the trash')));
    }
  };

  return (
    <div className="archive-page">
      <div className="header">
        <div className="archive-title">
          <button
            type="button"
            className="btn btn-secondary archive-back"
            onClick={() => navigate(`/archive${volume ? `?disk=${encodeURIComponent(volume)}` : ''}`)}
          >
            <ArrowLeft size={18} />
          </button>
          <h1>Free space</h1>
        </div>
      </div>

      <div className="archive-content">
        <TrashCards trash={trash} emptying={emptyTask.isRunning} progress={emptyTask.progress} onEmpty={emptyTrash} />

        <div className="archive-controls">
          <span>Disk:</span>
          {volumes.map((v) => (
            <button
              key={v.name}
              type="button"
              className={`archive-chip${v.name === volume ? ' active' : ''}`}
              onClick={() => { setSearchParams({ volume: v.name }); setShown(PAGE); }}
            >
              {v.name}{v.connected ? '' : ' (not connected)'}
            </button>
          ))}
        </div>

        <GoneSection volume={volume} gone={gone} onForget={forget} />

        <section className="tools-section">
          <h2><CopyIcon size={18} /> Identical copies inside a disk</h2>
          <p className="archive-muted">
            The same file at two or more places of one disk, usually a whole folder copied twice. Choose the folder that
            keeps them; the other copies go to <code>_papelera</code> on that disk. The photo is not discarded and the
            other disks do not change.
          </p>
          <div className="archive-toolbar">
            <span />
            <input
              className="input"
              placeholder="Filter by folder"
              value={filter}
              onChange={(e) => { setFilter(e.target.value); setShown(PAGE); }}
            />
          </div>
          {!duplicates && volume && <div className="gallery-loading"><div className="spinner"></div></div>}
          {duplicates && (
            <div className="archive-toolbar">
              <span>
                {groups.length.toLocaleString()} groups of folders ·{' '}
                {groups.reduce((sum, g) => sum + g.extra, 0).toLocaleString()} extra copies ·{' '}
                <strong>{size(groups.reduce((sum, g) => sum + g.bytes, 0))}</strong> to free
                {!connected && <span className="dialog-warn-text"> · connect «{volume}» to move them</span>}
              </span>
              <button
                type="button"
                className="btn btn-primary"
                disabled={!connected || busy || !pending.length}
                onClick={removeAll}
              >
                {removeTask.isRunning ? `Moving… ${removeTask.progress}%` : `Do all ${pending.length.toLocaleString()} as chosen`}
              </button>
            </div>
          )}
          {duplicates && groups.length === 0 && <p className="archive-muted">No identical copies inside this disk.</p>}
          {groups.slice(0, shown).map((group) => {
            const key = group.folders.join('|');
            return (
              <DuplicateGroup
                key={key}
                group={group}
                choice={choices[key]}
                onChange={(choice) => setChoices((current) => ({ ...current, [key]: choice }))}
                onRemove={() => remove([group])}
                busy={busy}
                connected={connected}
                done={done.has(key)}
              />
            );
          })}
          {groups.length > shown && (
            <button type="button" className="btn btn-secondary" onClick={() => setShown(shown + PAGE)}>
              Show more ({(groups.length - shown).toLocaleString()} left)
            </button>
          )}
        </section>
      </div>
    </div>
  );
}

export default ArchiveCleanup;
