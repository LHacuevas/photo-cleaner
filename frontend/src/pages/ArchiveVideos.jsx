import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, HardDrive, Search } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { useToast } from '../components/Toast';
import { HeavyVideos, ReviewVideos, TaskProgress } from '../components/VideoReduction';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { size } from '../utils/videos';
import './Archive.css';
import './ArchiveCompare.css';
import '../components/CatalogDialogs.css';
import '../components/CatalogPhotoCompare.css';
import './ArchiveVideos.css';

// Step 1: the heavy videos of a folder, reduced on the PC (the disk is only read)
function FindVideos({ volumes, onReduced }) {
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const connected = volumes.filter((v) => v.connected);
  const volume = searchParams.get('volume') && connected.some((v) => v.name === searchParams.get('volume'))
    ? searchParams.get('volume') : connected[0]?.name || '';
  const [path, setPath] = useState(searchParams.get('path') || '');
  const [found, setFound] = useState(null);
  const [searching, setSearching] = useState(false);
  const task = useBackgroundTask();
  const { setTaskId, status, isRunning } = task;

  const find = async () => {
    setSearching(true);
    setFound(null);
    setSearchParams({ volume, ...(path ? { path } : {}) });
    try {
      const response = await catalogAPI.videoCandidates(volume, path);
      setFound(response.data.videos);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se pueden buscar los vídeos'));
    } finally {
      setSearching(false);
    }
  };

  useEffect(() => {
    if (status === 'completed') {
      setFound(null);
      onReduced();
    }
  }, [status, onReduced]);

  const start = async (shas) => {
    try {
      const response = await catalogAPI.reduceVideos(volume, path, shas);
      setTaskId(response.data.task_id);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede empezar a reducir'));
    }
  };

  return (
    <section className="videos-section">
      <h2><span className="videos-step">1</span> Buscar vídeos pesados</h2>
      <p className="archive-muted">
        Vídeos con una tasa de bits alta para su tamaño, de la carpeta de un disco conectado. Se reducen en este PC
        (H.265 con la gráfica Intel) y el disco solo se lee: en él no cambia nada hasta que elijas.
      </p>
      <div className="compare-pickers">
        <label>
          <span className="archive-muted">Disco</span>
          <select className="input" value={volume} onChange={(e) => setSearchParams({ volume: e.target.value })}>
            {connected.length === 0 && <option value="">Ningún disco conectado</option>}
            {connected.map((v) => <option key={v.name} value={v.name}>{v.name} ({v.root})</option>)}
          </select>
        </label>
        <label className="videos-path">
          <span className="archive-muted">Carpeta (vacío: todo el disco)</span>
          <input
            className="input"
            value={path}
            placeholder="Todas las fotos/fotosHD"
            onChange={(e) => setPath(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && volume && find()}
          />
        </label>
        <button type="button" className="btn btn-secondary" onClick={find} disabled={!volume || searching || isRunning}>
          <Search size={16} /> {searching ? 'Leyendo los vídeos…' : 'Buscar'}
        </button>
      </div>

      <HeavyVideos found={found} task={task} onStart={start} showDisks emptyText="En esta carpeta no quedan vídeos por reducir." />
    </section>
  );
}

// Reduced videos made before the current settings (few keyframes: slow to jump through), not yet on a disk
function Outdated({ count, onDone }) {
  const toast = useToast();
  const { setTaskId, taskId, status, progress, isRunning, error, result } = useBackgroundTask();

  useEffect(() => {
    if (status === 'completed') {
      onDone();
    }
  }, [status, onDone]);

  if (!count && !taskId) {
    return null;
  }
  const start = async () => {
    try {
      const response = await catalogAPI.reencodeVideos();
      setTaskId(response.data.task_id);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede empezar'));
    }
  };
  return (
    <section className="videos-section">
      <p className="archive-muted">
        {count > 0 && (
          <>
            {count.toLocaleString()} vídeos reducidos se hicieron con un ajuste antiguo: tienen pocos fotogramas clave, así que
            saltar a un minuto es lento. Vuelve a hacerlos (los originales se leen de los discos conectados).{' '}
          </>
        )}
        <button type="button" className="archive-chip" disabled={!count || isRunning} onClick={start}>
          Volver a hacerlos
        </button>
      </p>
      {taskId && <TaskProgress status={status} progress={progress} label="Reduciendo otra vez" />}
      {isRunning && (
        <button type="button" className="archive-chip" onClick={() => catalogAPI.cancelTask(taskId)}>
          Parar tras el vídeo actual
        </button>
      )}
      {error && <p className="dialog-warn-text">{error}</p>}
      {result && (
        <p className="archive-muted">
          {result.redone} hechos de nuevo
          {result.not_connected > 0 && ` · ${result.not_connected} esperan a que conectes su disco`}
          {result.failed > 0 && ` · ${result.failed} han fallado (se conserva la versión anterior)`}
        </p>
      )}
    </section>
  );
}

// Step 3: put the chosen reduced videos in place of their originals, on every connected disk
function Apply({ toApply, setAside, trash, onApplied }) {
  const toast = useToast();
  const { setTaskId, taskId, status, progress, isRunning, error, result } = useBackgroundTask();
  const disks = Object.entries(toApply);
  const ready = disks.filter(([, d]) => d.connected);
  const videos = ready.reduce((sum, [, d]) => sum + d.videos, 0);
  const saves = ready.reduce((sum, [, d]) => sum + d.saves, 0);
  const trashed = ready.reduce((sum, [, d]) => sum + d.trash, 0);
  const trashedBytes = ready.reduce((sum, [, d]) => sum + d.trash_bytes, 0);

  useEffect(() => {
    if (status === 'completed') {
      onApplied();
    }
  }, [status, onApplied]);

  const start = async () => {
    try {
      const response = await catalogAPI.applyVideos();
      setTaskId(response.data.task_id);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede empezar'));
    }
  };

  if (!disks.length && !Object.keys(setAside).length && !Object.keys(trash).length && !taskId) {
    return null;
  }
  const work = [
    videos > 0 && `poner ${videos.toLocaleString()} vídeos reducidos (ahorra ${size(saves)})`,
    trashed > 0 && `mover ${trashed.toLocaleString()} vídeos borrados a _papelera (${size(trashedBytes)})`,
  ].filter(Boolean).join(' y ');
  return (
    <section className="videos-section">
      <h2><span className="videos-step">3</span> Poner los vídeos reducidos en los discos</h2>
      <p className="archive-muted">
        En cada disco que tenga el original: el original se mueve a <code>_originales_reemplazados</code> en ese
        disco (no se borra) y el vídeo reducido ocupa su sitio, con el mismo nombre y fecha, comprobado tras copiarlo.
        Los vídeos que elegiste borrar se mueven a <code>_papelera</code> en cada disco.
        Un disco que conectes más tarde lo recibe la próxima vez.
      </p>
      {disks.map(([name, d]) => (
        <div key={name} className="videos-disk">
          <HardDrive size={14} /> <strong>{name}</strong>:
          {d.videos > 0 && ` ${d.videos.toLocaleString()} vídeos reducidos, ahorra ${size(d.saves)}`}
          {d.videos > 0 && d.trash > 0 && ' ·'}
          {d.trash > 0 && ` ${d.trash.toLocaleString()} a _papelera (${size(d.trash_bytes)})`}
          {d.connected ? <span className="dialog-ok"> · conectado</span> : <span className="dialog-warn"> · sin conectar</span>}
        </div>
      ))}
      {disks.length > 0 && (
        <button type="button" className="btn btn-primary" disabled={!work || isRunning} onClick={start}>
          {work ? `En los discos conectados: ${work}` : 'Conecta un disco para seguir'}
        </button>
      )}
      {taskId && <TaskProgress status={status} progress={progress} label="Sustituyendo" />}
      {error && <p className="dialog-warn-text">{error}</p>}
      {result && (
        <div className="dialog-result">
          <CheckCircle2 size={14} className="dialog-ok" /> {result.replaced} sustituidos; se liberarán {size(result.saved_bytes)}
          cuando se borren los originales apartados
          {result.trashed > 0 && ` · ${result.trashed} movidos a _papelera (${size(result.trashed_bytes)})`}
          {result.error_count > 0 && (
            <details>
              <summary className="dialog-warn-text">{result.error_count} no se han podido sustituir</summary>
              {result.errors.map((e) => <div key={e.path} className="archive-muted">{e.path}: {e.error}</div>)}
            </details>
          )}
        </div>
      )}
      {Object.keys(setAside).length > 0 && (
        <div className="videos-aside">
          <strong>Originales apartados</strong>
          {Object.entries(setAside).map(([name, a]) => (
            <div key={name} className="archive-muted">
              {name}: {a.videos.toLocaleString()} vídeos, {size(a.bytes)} en <code>_originales_reemplazados</code>
            </div>
          ))}
          <div className="archive-muted">
            Borra esa carpeta a mano cuando los vídeos reducidos estén en todos los discos: es entonces cuando se libera el espacio.
          </div>
        </div>
      )}
      {Object.keys(trash).length > 0 && (
        <div className="videos-aside">
          <strong>Vídeos borrados</strong>
          {Object.entries(trash).map(([name, a]) => (
            <div key={name} className="archive-muted">
              {name}: {a.videos.toLocaleString()} vídeos, {size(a.bytes)} en <code>_papelera</code>
            </div>
          ))}
          <div className="archive-muted">Vacía esa carpeta a mano cuando tengas la seguridad de que no los quieres.</div>
        </div>
      )}
    </section>
  );
}

function ArchiveVideos() {
  const navigate = useNavigate();
  const toast = useToast();
  const [volumes, setVolumes] = useState([]);
  const [overview, setOverview] = useState(null);
  // Decided in this visit: a refresh asked for before a choice was saved must not bring it back
  const decided = useRef(new Set());

  const dropDecided = (data) => data && {
    ...data, pending: data.pending.filter((v) => !decided.current.has(v.original_sha256)),
  };
  const loadOverview = useCallback(() => (
    catalogAPI.videosOverview()
      .then((response) => setOverview(dropDecided(response.data)))
      .catch((err) => toast.error(apiErrorMessage(err, 'No se pueden cargar los vídeos reducidos')))
  ), [toast]);
  const load = useCallback(() => {
    catalogAPI.volumes(true)
      .then((response) => setVolumes(response.data))
      .catch((err) => toast.error(apiErrorMessage(err, 'No se pueden cargar los discos catalogados')));
    loadOverview();
  }, [toast, loadOverview]);
  // The next video shows at once; step 3's numbers catch up in the background (no need to look at the disks)
  const onDecided = useCallback((shas) => {
    shas.forEach((sha) => decided.current.add(sha));
    setOverview(dropDecided);
    loadOverview();
  }, [loadOverview]);

  const acceptAll = async (pending) => {
    await catalogAPI.acceptAllVideos();
    return { accepted: pending.map((v) => v.original_sha256) };
  };

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="archive-page archive-wide">
      <div className="header">
        <div className="archive-title">
          <button type="button" className="btn btn-secondary archive-back" onClick={() => navigate('/archive')}>
            <ArrowLeft size={18} />
          </button>
          <h1>Reducir vídeos</h1>
        </div>
      </div>
      <div className="archive-content">
        <FindVideos volumes={volumes} onReduced={load} />
        {overview && <Outdated count={overview.outdated} onDone={loadOverview} />}
        {overview && (
          <ReviewVideos
            pending={overview.pending}
            decide={(video, keep) => catalogAPI.decideVideo(video.original_sha256, keep)}
            acceptAll={acceptAll}
            originalUrl={(video) => catalogImages.original(video.volume, video.rel_path)}
            place={(video) => `${video.volume}: `}
            deleteText={'El reducido se borra de este PC. El original se mueve a la carpeta _papelera de cada disco '
              + 'que lo tenga (en el paso 3), y esa carpeta la vacías tú a mano.'}
            missingText={(video) => `Conecta «${video.volume}» para reproducir el original`}
            onDecided={onDecided}
          />
        )}
        {overview && (
          <Apply toApply={overview.to_apply} setAside={overview.set_aside} trash={overview.trash} onApplied={load} />
        )}
        {overview?.failed.length > 0 && (
          <details className="videos-section">
            <summary className="dialog-warn-text">{overview.failed.length} vídeos no se han podido reducir</summary>
            {overview.failed.map((v) => (
              <div key={v.original_sha256} className="archive-muted">{v.volume}: {v.rel_path} — {v.error}</div>
            ))}
          </details>
        )}
      </div>
    </div>
  );
}

export default ArchiveVideos;
