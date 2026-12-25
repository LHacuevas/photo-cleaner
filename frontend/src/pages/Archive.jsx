import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle, ArrowLeft, ArrowLeftRight, BookImage, CheckCheck, CheckCircle2, ChevronDown, ChevronRight, CircleDashed,
  Copy, Eraser, Film, HardDrive, LifeBuoy, RefreshCw, Square, CheckSquare, Star,
} from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import { useToast } from '../components/Toast';
import CatalogCommands from '../components/CatalogCommands';
import CatalogSyncDialog from '../components/CatalogSyncDialog';
import OpenInExplorer from '../components/OpenInExplorer';
import { formatFileSize } from '../utils/format';
import './Archive.css';

const CONNECTED_POLL_MS = 15000;

const SORTS = {
  size: { label: 'Space', compare: (a, b) => b.bytes - a.bytes },
  name: { label: 'Name', compare: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }) },
  average: { label: 'Avg / photo', compare: (a, b) => averagePhoto(a) - averagePhoto(b) },
};

function size(bytes) {
  return bytes ? formatFileSize(bytes) : '—';
}

function averagePhoto(node) {
  return node.photos ? node.photo_bytes / node.photos : Infinity;
}

function utcDate(value) {
  return value ? new Date(`${value}Z`).toLocaleString() : 'never';
}

// copies[n] = photos and videos readable on n backup disks
function copySlot(n, disks) {
  if (n === disks) {
    return { label: disks === 2 ? 'on both disks' : `on all ${disks} disks`, tone: 'good' };
  }
  if (n === 0) {
    return { label: 'on no backup disk', tone: 'none' };
  }
  if (n === 1) {
    return { label: 'on 1 disk only', tone: 'critical' };
  }
  return { label: `on ${n} of ${disks} disks`, tone: 'warning' };
}

function copiesTitle(copies, disks) {
  const total = copies.reduce((a, b) => a + b, 0);
  if (!total) {
    return 'No photos or videos';
  }
  return copies
    .map((count, n) => ({ count, n }))
    .filter(({ count }) => count)
    .reverse()
    .map(({ count, n }) => `${count.toLocaleString()} ${copySlot(n, disks).label} (${Math.round((100 * count) / total)}%)`)
    .join('\n');
}

function CopiesBar({ copies, disks, large = false }) {
  const total = copies.reduce((a, b) => a + b, 0);
  if (!total) {
    return <span className="archive-muted">—</span>;
  }
  return (
    <div className={`copies-bar${large ? ' large' : ''}`} title={copiesTitle(copies, disks)}>
      {copies
        .map((count, n) => ({ count, n }))
        .reverse()
        .filter(({ count }) => count)
        .map(({ count, n }) => (
          <span
            key={n}
            className={`copies-segment tone-${copySlot(n, disks).tone}`}
            style={{ flexGrow: count }}
          />
        ))}
    </div>
  );
}

function ReviewControl({ node, busy, onReview }) {
  if (node.review === 'none') {
    // Nothing of its own to check: its state is that of its subfolders
    return node.reviewed ? (
      <CheckCircle2 size={18} className="review-icon reviewed" aria-label="Reviewed (all subfolders)" />
    ) : (
      <CircleDashed size={18} className="review-icon pending" aria-label="Subfolders pending" />
    );
  }
  const titles = {
    pending: 'Mark this folder\'s own files as reviewed',
    ok: `Reviewed on ${utcDate(node.reviewed_at)}. Click to unmark.`,
    changed: `Changed since it was reviewed on ${utcDate(node.reviewed_at)}: files were added, removed or `
      + 'replaced. Click to review it again.',
  };
  const Icon = node.review === 'ok' ? CheckSquare : node.review === 'changed' ? AlertTriangle : Square;
  return (
    <button
      type="button"
      className={`review-toggle review-${node.review}`}
      title={titles[node.review]}
      aria-label={titles[node.review]}
      aria-pressed={node.review === 'ok'}
      disabled={busy}
      onClick={(e) => {
        e.stopPropagation();
        onReview(node, node.review !== 'ok', false);
      }}
    >
      <Icon size={18} />
    </button>
  );
}

function media(node) {
  return node.photos + node.videos;
}

function favoritesPending(node) {
  return node.fav_reviewed < media(node);
}

// Favorites of the folder and how much of it has been looked at in search of them (on any disk)
function FavoritesCell({ node, onOpen }) {
  const total = media(node);
  if (!total) {
    return <span className="archive-muted">—</span>;
  }
  const share = Math.min(1, node.fav_reviewed / total);
  return (
    <button
      type="button"
      className="archive-favorites"
      onClick={onOpen}
      title={`${node.favorites.toLocaleString()} favorites · ${node.fav_reviewed.toLocaleString()} of `
        + `${total.toLocaleString()} photos and videos looked at in search of favorites. Click to see the photos.`}
    >
      <Star size={13} className="favorite-inline" fill={node.favorites ? 'currentColor' : 'none'} />
      <span className="num">{node.favorites.toLocaleString()}</span>
      {share >= 1 ? (
        <CheckCircle2 size={14} className="reviewed-label" aria-label="looked at" />
      ) : (
        <span className="fav-track"><span className="fav-fill" style={{ width: `${share * 100}%` }} /></span>
      )}
    </button>
  );
}

function SummaryTile({ label, value, detail, children }) {
  return (
    <div className="archive-tile">
      <div className="archive-tile-label">{label}</div>
      <div className="archive-tile-value">{value}</div>
      {detail && <div className="archive-tile-detail">{detail}</div>}
      {children}
    </div>
  );
}

function Archive() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const [volumes, setVolumes] = useState([]);
  const [tree, setTree] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busyPath, setBusyPath] = useState(null);
  const [expanded, setExpanded] = useState(() => new Set(['']));
  const [sort, setSort] = useState('size');
  const [onlyPending, setOnlyPending] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [onlyFavoritesPending, setOnlyFavoritesPending] = useState(false);

  const selected = searchParams.get('disk') || volumes[0]?.name || null;

  const loadVolumes = useCallback((refresh = false, quiet = false) => (
    catalogAPI.volumes(refresh)
      .then((response) => setVolumes(response.data))
      .catch((error) => !quiet && toast.error(apiErrorMessage(error, 'Cannot load the catalogued disks')))
  ), [toast]);

  useEffect(() => {
    loadVolumes().finally(() => setLoading(false));
    // Plugging or unplugging a disk shows up by itself
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') {
        loadVolumes(true, true);
      }
    }, CONNECTED_POLL_MS);
    return () => clearInterval(timer);
  }, [loadVolumes]);

  const loadTree = useCallback(async (volume) => {
    try {
      const response = await catalogAPI.folders(volume);
      setTree(response.data);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot load the folders of this disk'));
    }
  }, [toast]);

  useEffect(() => {
    if (!selected) {
      return;
    }
    setTree(null);
    setExpanded(new Set(['']));
    loadTree(selected);
  }, [selected, loadTree]);

  const nodes = useMemo(() => {
    const byPath = new Map();
    for (const folder of tree?.folders || []) {
      byPath.set(folder.path, folder);
    }
    return byPath;
  }, [tree]);

  const disks = tree?.backups.length || 0;
  const root = nodes.get('');

  // On opening a disk, go down while a folder holds just one subfolder ("Fotos"): that level says nothing
  const openedVolume = tree?.volume;
  useEffect(() => {
    if (!openedVolume) {
      return;
    }
    const open = new Set(['']);
    let node = nodes.get('');
    while (node && node.children.length === 1 && node.own_files === 0) {
      node = nodes.get(node.children[0]);
      open.add(node.path);
    }
    setExpanded(open);
    // Only when another disk is opened, not when the tree reloads after a review
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openedVolume]);

  const rows = useMemo(() => {
    const result = [];
    const visit = (node, depth) => {
      result.push({ node, depth });
      if (!expanded.has(node.path)) {
        return;
      }
      node.children
        .map((path) => nodes.get(path))
        .filter((child) => (!onlyPending || !child.reviewed) && (!onlyFavoritesPending || favoritesPending(child)))
        .sort(SORTS[sort].compare)
        .forEach((child) => visit(child, depth + 1));
    };
    if (root) {
      visit(root, 0);
    }
    return result;
  }, [nodes, root, expanded, sort, onlyPending, onlyFavoritesPending]);

  // A folder with photos of its own opens alone; one that only holds subfolders, with them
  const openFolder = (node) => {
    const params = new URLSearchParams({ volume: tree.volume, path: node.path });
    if (!node.own_media) {
      params.set('sub', '1');
    }
    navigate(`/archive/review?${params.toString()}`);
  };

  const lookForFavorites = async () => {
    try {
      const next = (await catalogAPI.nextPendingFolder(selected)).data.path;
      if (next === null) {
        toast.success(`Every folder of ${selected} has been looked at in search of favorites`);
        return;
      }
      navigate(`/archive/review?${new URLSearchParams({ volume: selected, path: next }).toString()}`);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot find the next folder'));
    }
  };

  const toggle = (path) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(path)) {
        next.delete(path);
      } else {
        next.add(path);
      }
      return next;
    });
  };

  const expandAll = () => setExpanded(new Set(tree.folders.filter((f) => f.children.length).map((f) => f.path)));

  const review = async (node, reviewed, recursive) => {
    if (!reviewed && recursive && node.folders_reviewed > 1
      && !window.confirm(`Clear the review of the ${node.folders_reviewed} folders inside «${node.name}»?`)) {
      return;
    }
    const pending = node.folders_to_review - node.folders_reviewed;
    if (reviewed && recursive && pending > 1
      && !window.confirm(`Mark the ${pending} folders not yet reviewed inside «${node.name}» as reviewed?`)) {
      return;
    }
    setBusyPath(node.path);
    try {
      await catalogAPI.review(tree.volume, node.path, reviewed, recursive);
      await loadTree(tree.volume);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'Cannot save the review'));
    } finally {
      setBusyPath(null);
    }
  };

  const selectDisk = (name) => setSearchParams({ disk: name });

  return (
    <div className="archive-page">
      <div className="header">
        <div className="archive-title">
          <button type="button" className="btn btn-secondary archive-back" onClick={() => navigate('/')}>
            <ArrowLeft size={18} />
          </button>
          <h1>Archive catalog</h1>
        </div>
        <div className="archive-title">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(`/archive/compare${selected ? `?a=${encodeURIComponent(selected)}` : ''}`)}
            disabled={volumes.length < 2}
            title="What one disk has that the other lacks, folder by folder"
          >
            <ArrowLeftRight size={18} />
            Compare disks
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setSyncing(true)}
            disabled={volumes.length < 2}
            title="Give every backup disk what it lacks of the others"
          >
            <Copy size={18} />
            Sync disks
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={lookForFavorites}
            disabled={!selected}
            title="Open the next folder of this disk whose photos you have not yet looked at in search of favorites"
          >
            <Star size={18} />
            Look for favorites
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(`/archive/videos${selected ? `?volume=${encodeURIComponent(selected)}` : ''}`)}
            title="Make heavy videos smaller (H.265), choosing video by video, and put them on every disk"
          >
            <Film size={18} />
            Reduce videos
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate('/archive/favorites')}
            title="Find favorites by date, place, camera or folder, and copy them to a folder of the PC for an album"
          >
            <BookImage size={18} />
            Album
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(`/archive/cleanup${selected ? `?volume=${encodeURIComponent(selected)}` : ''}`)}
            title="Identical copies inside a disk, and emptying the trash of each disk"
          >
            <Eraser size={18} />
            Free space
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => navigate(`/archive/rescue${selected ? `?volume=${encodeURIComponent(selected)}` : ''}`)}
            title="Save what is left of damaged photos that have no good copy"
          >
            <LifeBuoy size={18} />
            Rescue
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              loadVolumes(true);
              if (selected) {
                loadTree(selected);
              }
            }}
            disabled={!selected}
            title="Reload: after scanning a disk with catalog.py, or to check which disks are connected"
          >
            <RefreshCw size={18} />
            Reload
          </button>
        </div>
      </div>

      <div className="archive-content">
        {loading && <div className="gallery-loading"><div className="spinner"></div></div>}

        {!loading && volumes.length === 0 && (
          <div className="card archive-empty">
            <HardDrive size={48} opacity={0.4} />
            <h3>No disks catalogued yet</h3>
            <p>Catalogue a disk from the backend folder: <code>python catalog.py escanear E:\ --nombre &quot;WD 4TB&quot;</code></p>
          </div>
        )}

        {volumes.length > 0 && (
          <div className="archive-disks" role="tablist">
            {volumes.map((volume) => (
              <button
                key={volume.name}
                type="button"
                role="tab"
                aria-selected={volume.name === selected}
                className={`archive-disk${volume.name === selected ? ' active' : ''}`}
                onClick={() => selectDisk(volume.name)}
              >
                <HardDrive size={18} />
                <span className="archive-disk-name">{volume.name}</span>
                <span className="archive-disk-meta">
                  {size(volume.bytes)} · {volume.files.toLocaleString()} files · {volume.role}
                </span>
                <span
                  className={`archive-disk-status${volume.connected ? ' online' : ''}`}
                  title={volume.connected
                    ? 'Connected now: full-size photos can be opened from it'
                    : 'Not connected: thumbnails and the catalog still work'}
                >
                  <span className="status-dot" aria-hidden="true" />
                  {volume.connected ? `Connected · ${volume.root}` : 'Not connected'}
                </span>
              </button>
            ))}
          </div>
        )}

        {selected && !tree && !loading && <div className="gallery-loading"><div className="spinner"></div></div>}

        {root && (
          <>
            <div className="archive-summary">
              <SummaryTile
                label="Space"
                value={size(root.bytes)}
                detail={`${root.files.toLocaleString()} files · scanned ${utcDate(tree.last_scanned)}`}
              />
              <SummaryTile
                label="Photos"
                value={root.photos.toLocaleString()}
                detail={`${size(root.photo_bytes)} · ${root.videos.toLocaleString()} videos (${size(root.video_bytes)})`}
              />
              <SummaryTile
                label="Average per photo"
                value={root.photos ? size(root.photo_bytes / root.photos) : '—'}
                detail="whole disk"
              />
              <SummaryTile
                label="Reviewed"
                value={`${root.folders_reviewed} / ${root.folders_to_review} folders`}
                detail={`${root.bytes ? Math.round((100 * root.reviewed_bytes) / root.bytes) : 0}% of the space`
                  + (root.reviewed ? ' · all done' : '')}
              >
                <div className="review-progress">
                  <span style={{ width: `${root.bytes ? (100 * root.reviewed_bytes) / root.bytes : 0}%` }} />
                </div>
              </SummaryTile>
              <SummaryTile
                label={`Copies on the ${disks} backup disk${disks === 1 ? '' : 's'}`}
                value={root.copies[disks] && root.copies.reduce((a, b) => a + b, 0)
                  ? `${Math.round((100 * root.copies[disks]) / root.copies.reduce((a, b) => a + b, 0))}% on all`
                  : '—'}
                detail={tree.backups.join(', ')}
              >
                <CopiesBar copies={root.copies} disks={disks} large />
              </SummaryTile>
              <SummaryTile
                label="Favorites"
                value={root.favorites.toLocaleString()}
                detail={media(root)
                  ? `${Math.round((100 * root.fav_reviewed) / media(root))}% of the photos and videos looked at`
                  : 'no photos'}
              >
                <div className="review-progress">
                  <span style={{ width: `${media(root) ? (100 * root.fav_reviewed) / media(root) : 0}%` }} />
                </div>
              </SummaryTile>
            </div>

            {(root.problems > 0 || root.gone > 0) && (
              <div className="archive-warning">
                <AlertTriangle size={18} />
                <span>
                  {root.problems > 0 && `${root.problems.toLocaleString()} files are unreadable, empty or damaged. `}
                  {root.gone > 0 && `${root.gone.toLocaleString()} catalogued files are no longer on the disk. `}
                  See <code>python catalog.py cobertura</code> for the list.
                </span>
              </div>
            )}

            <div className="archive-toolbar">
              <div className="archive-legend" aria-label="Copies legend">
                {Array.from({ length: disks + 1 }, (_, n) => disks - n)
                  .filter((n) => n > 0 || root.copies[0] > 0)
                  .map((n) => {
                    const slot = copySlot(n, disks);
                    return (
                      <span key={n} className="legend-item">
                        <span className={`legend-swatch tone-${slot.tone}`} />
                        {slot.label}
                      </span>
                    );
                  })}
              </div>
              <div className="archive-controls">
                <label className="archive-check">
                  <input type="checkbox" checked={onlyPending} onChange={(e) => setOnlyPending(e.target.checked)} />
                  Only not reviewed
                </label>
                <label className="archive-check" title="Only the folders with photos not yet looked at in search of favorites">
                  <input
                    type="checkbox"
                    checked={onlyFavoritesPending}
                    onChange={(e) => setOnlyFavoritesPending(e.target.checked)}
                  />
                  Favorites pending
                </label>
                <span className="archive-muted">Sort:</span>
                {Object.entries(SORTS).map(([key, { label }]) => (
                  <button
                    key={key}
                    type="button"
                    className={`archive-chip${sort === key ? ' active' : ''}`}
                    onClick={() => setSort(key)}
                  >
                    {label}
                  </button>
                ))}
                <button type="button" className="archive-chip" onClick={expandAll}>Expand all</button>
                <button type="button" className="archive-chip" onClick={() => setExpanded(new Set(['']))}>
                  Collapse
                </button>
              </div>
            </div>

            <div className="archive-table" role="treegrid" aria-label={`Folders of ${tree.volume}`}>
              <div className="archive-row archive-head" role="row">
                <span role="columnheader">Folder</span>
                <span role="columnheader">Space (share of the parent folder)</span>
                <span role="columnheader" className="num">Photos</span>
                <span role="columnheader" className="num">Avg / photo</span>
                <span role="columnheader">Copies</span>
                <span role="columnheader">Reviewed</span>
                <span role="columnheader" title="Favorites, and how much has been looked at in search of them">Favorites</span>
                <span role="columnheader" />
              </div>
              {rows.map(({ node, depth }) => {
                const parent = node.parent !== null ? nodes.get(node.parent) : null;
                const share = parent?.bytes ? node.bytes / parent.bytes : 1;
                const busy = busyPath !== null;
                return (
                  <div
                    key={node.path}
                    role="row"
                    aria-level={depth + 1}
                    aria-expanded={node.children.length ? expanded.has(node.path) : undefined}
                    className={`archive-row${node.reviewed ? ' is-reviewed' : ''}`}
                  >
                    <span className="archive-name" style={{ paddingLeft: `${depth * 1.1}rem` }}>
                      {node.children.length ? (
                        <button
                          type="button"
                          className="archive-expand"
                          onClick={() => toggle(node.path)}
                          aria-label={expanded.has(node.path) ? 'Collapse' : 'Expand'}
                        >
                          {expanded.has(node.path) ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                        </button>
                      ) : (
                        <span className="archive-expand" />
                      )}
                      <ReviewControl node={node} busy={busy} onReview={review} />
                      <span className="archive-folder" title={node.path || node.name}>{node.name}</span>
                      {(node.problems > 0 || node.gone > 0) && (
                        <span
                          className="archive-problem"
                          title={`${node.problems} unreadable, empty or damaged · ${node.gone} no longer on the disk`}
                        >
                          <AlertTriangle size={14} aria-label={`${node.problems} with problems, ${node.gone} gone`} />
                        </span>
                      )}
                    </span>
                    <span
                      className="archive-space"
                      title={`${size(node.bytes)} · ${Math.round(share * 100)}% of ${parent ? parent.name : 'the disk'}`
                        + (node.own_files ? `\nIts own files: ${node.own_files} (${size(node.own_bytes)})` : '')}
                    >
                      <span className="space-track">
                        <span className="space-fill" style={{ width: `${Math.max(share * 100, node.bytes ? 0.5 : 0)}%` }} />
                      </span>
                      <span className="space-value">{size(node.bytes)}</span>
                    </span>
                    <span className="num" title={`${node.videos} videos (${size(node.video_bytes)})`}>
                      {node.photos.toLocaleString()}
                    </span>
                    <span className="num">{node.photos ? size(node.photo_bytes / node.photos) : '—'}</span>
                    <span><CopiesBar copies={node.copies} disks={disks} /></span>
                    <span className="archive-reviewed">
                      {node.folders_to_review === 0 ? (
                        <span className="archive-muted">—</span>
                      ) : node.reviewed ? (
                        <span className="reviewed-label">
                          <CheckCircle2 size={14} /> done
                        </span>
                      ) : (
                        <span title={`${Math.round((100 * node.reviewed_bytes) / (node.bytes || 1))}% of the space`}>
                          {node.folders_reviewed}/{node.folders_to_review}
                          {node.review === 'changed' && <span className="changed-label"> · changed</span>}
                        </span>
                      )}
                    </span>
                    <span><FavoritesCell node={node} onOpen={() => openFolder(node)} /></span>
                    <span className="archive-actions">
                      <OpenInExplorer
                        volume={tree.volume}
                        path={node.path}
                        connected={volumes.find((v) => v.name === tree.volume)?.connected}
                      />
                      {node.children.length > 0 && (
                        <button
                          type="button"
                          className="archive-chip"
                          disabled={busy}
                          onClick={() => review(node, !node.reviewed, true)}
                          title={node.reviewed
                            ? 'Clear the review of this folder and everything inside it'
                            : 'Mark this folder and everything inside it as reviewed'}
                        >
                          <CheckCheck size={14} />
                          {node.reviewed ? 'Unmark all' : 'Mark all'}
                        </button>
                      )}
                    </span>
                  </div>
                );
              })}
            </div>
          </>
        )}

        {volumes.length > 0 && (
          <div className="archive-commands">
            <CatalogCommands volumes={volumes} showVolumes={false} />
          </div>
        )}
      </div>

      {syncing && (
        <CatalogSyncDialog
          volumes={volumes}
          onClose={() => setSyncing(false)}
          onDone={() => {
            loadVolumes(true);
            if (selected) {
              loadTree(selected);
            }
          }}
        />
      )}
    </div>
  );
}

export default Archive;
