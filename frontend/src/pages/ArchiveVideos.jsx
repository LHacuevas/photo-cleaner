import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowDown, ArrowLeft, ArrowUp, CheckCircle2, Film, HardDrive, Search, Trash2 } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { useToast } from '../components/Toast';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import './Archive.css';
import './ArchiveCompare.css';
import '../components/CatalogDialogs.css';
import '../components/CatalogPhotoCompare.css';
import './ArchiveVideos.css';

function size(bytes) {
  return bytes ? formatFileSize(bytes) : '0 B';
}

function duration(seconds) {
  if (!seconds) {
    return '—';
  }
  const s = Math.round(seconds);
  if (s >= 3600) {
    return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
  }
  return s >= 60 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` : `${s} s`;
}

// Seconds two linked players may differ by: a seek closer than this is the echo of the other's
const SYNC_TOLERANCE = 0.15;
const DRIFT_TOLERANCE = 0.3;

// Sent or received by WhatsApp: already compressed by it, reducing them again gains little
const isWhatsApp = (path) => /whatsapp/i.test(path) || /(^|\/)VID-\d{8}-WA\d+/i.test(path);

// Columns of the list of videos to reduce: how each one sorts (first click: biggest first, except names)
const COLUMNS = [
  { key: 'name', label: 'Vídeo', value: (v) => v.rel_path.split('/').pop().toLowerCase(), text: true },
  { key: 'quality', label: 'Calidad', value: (v) => Math.max(v.width, v.height) },
  { key: 'duration', label: 'Duración', value: (v) => v.duration, num: true },
  { key: 'mbps', label: 'Mbps', value: (v) => v.mbps, num: true },
  { key: 'size', label: 'Tamaño', value: (v) => v.size, num: true },
  { key: 'estimated', label: '≈ Reducido', value: (v) => v.estimated_size, num: true },
  { key: 'saves', label: 'Ahorra', value: (v) => v.size - v.estimated_size, num: true },
  { key: 'disks', label: 'Discos', value: (v) => v.disks, num: true },
];

function resolution(width, height) {
  const side = Math.max(width || 0, height || 0);
  if (side >= 3000) return '4K';
  if (side >= 1900) return '1080p';
  if (side >= 1200) return '720p';
  return side ? `${Math.min(width, height)}p` : '—';
}

function TaskProgress({ status, progress, label }) {
  if (!status) {
    return null;
  }
  return (
    <div className="dialog-progress">
      <div className="review-progress"><span style={{ width: `${progress}%` }} /></div>
      <span className="archive-muted">
        {status === 'completed' ? 'Terminado' : status === 'failed' ? 'Ha fallado' : status === 'cancelled' ? 'Parado' : `${label}… ${progress}%`}
      </span>
    </div>
  );
}

// Step 1: the heavy videos of a folder, reduced on the PC (the disk is only read)
function FindVideos({ volumes, onReduced }) {
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const connected = volumes.filter((v) => v.connected);
  const volume = searchParams.get('volume') && connected.some((v) => v.name === searchParams.get('volume'))
    ? searchParams.get('volume') : connected[0]?.name || '';
  const [path, setPath] = useState(searchParams.get('path') || '');
  const [found, setFound] = useState(null);
  const [chosen, setChosen] = useState(new Set());
  const [searching, setSearching] = useState(false);
  const [sort, setSort] = useState({ key: 'saves', descending: true });
  const [hideWhatsApp, setHideWhatsApp] = useState(true);
  const { setTaskId, taskId, status, progress, isRunning, error, result } = useBackgroundTask();

  const sortBy = (column) => setSort((current) => (current.key === column.key
    ? { key: column.key, descending: !current.descending }
    : { key: column.key, descending: !column.text }));
  const sorted = useMemo(() => {
    if (!found) {
      return [];
    }
    const { value, text } = COLUMNS.find((c) => c.key === sort.key);
    const order = sort.descending ? -1 : 1;
    return found.filter((v) => !hideWhatsApp || !isWhatsApp(v.rel_path)).sort((a, b) => {
      const x = value(a);
      const y = value(b);
      return order * (text ? x.localeCompare(y, undefined, { numeric: true }) : x - y);
    });
  }, [found, sort, hideWhatsApp]);
  const whatsAppCount = useMemo(() => (found || []).filter((v) => isWhatsApp(v.rel_path)).length, [found]);

  const find = async () => {
    setSearching(true);
    setFound(null);
    setSearchParams({ volume, ...(path ? { path } : {}) });
    try {
      const response = await catalogAPI.videoCandidates(volume, path);
      setFound(response.data.videos);
      setChosen(new Set(response.data.videos.map((v) => v.sha256)));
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

  const start = async () => {
    try {
      const response = await catalogAPI.reduceVideos(volume, path, selected.map((v) => v.sha256));
      setTaskId(response.data.task_id);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede empezar a reducir'));
    }
  };

  const toggle = (sha) => setChosen((current) => {
    const next = new Set(current);
    if (next.has(sha)) {
      next.delete(sha);
    } else {
      next.add(sha);
    }
    return next;
  });

  // Only what is shown counts: a hidden (WhatsApp) video is never reduced, even if it was ticked
  const selected = sorted.filter((v) => chosen.has(v.sha256));
  const bytes = selected.reduce((sum, v) => sum + v.size, 0);
  const saves = selected.reduce((sum, v) => sum + v.size - v.estimated_size, 0);
  const seconds = selected.reduce((sum, v) => sum + v.duration, 0);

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

      {found && found.length === 0 && <p className="archive-muted">En esta carpeta no quedan vídeos por reducir.</p>}
      {found && found.length > 0 && (
        <>
          <div className="videos-bar">
            <span>
              <strong>{selected.length.toLocaleString()}</strong> de {sorted.length.toLocaleString()} vídeos ·
              {' '}{size(bytes)} → unos {size(bytes - saves)} · <strong>ahorra unos {size(saves)}</strong>
              <span className="archive-muted"> · {duration(seconds)} de vídeo, unos {duration(seconds / 3)} en reducirlos</span>
            </span>
            <span>
              {whatsAppCount > 0 && (
                <label className="archive-check" title="Enviados o recibidos por WhatsApp: ya están comprimidos, ganan poco">
                  <input type="checkbox" checked={hideWhatsApp} onChange={(e) => setHideWhatsApp(e.target.checked)} />
                  Ocultar los de WhatsApp ({whatsAppCount.toLocaleString()})
                </label>
              )}
              <button type="button" className="archive-chip" onClick={() => setChosen(new Set(sorted.map((v) => v.sha256)))}>Todos</button>
              <button type="button" className="archive-chip" onClick={() => setChosen(new Set())}>Ninguno</button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={!selected.length || isRunning || !!taskId && !['completed', 'failed', 'cancelled'].includes(status)}
                onClick={start}
              >
                <Film size={16} /> Reducir {selected.length.toLocaleString()} vídeos
              </button>
            </span>
          </div>
          <div className="videos-table-wrap">
            <table className="videos-table">
              <thead>
                <tr>
                  <th />
                  {COLUMNS.map((column) => (
                    <th
                      key={column.key}
                      className={column.num ? 'num' : undefined}
                      aria-sort={sort.key === column.key ? (sort.descending ? 'descending' : 'ascending') : undefined}
                    >
                      <button type="button" className="videos-sort" onClick={() => sortBy(column)}>
                        {column.label}
                        {sort.key === column.key && (sort.descending ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}
                      </button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {sorted.map((v) => (
                  <tr key={v.sha256} onClick={() => toggle(v.sha256)}>
                    <td><input type="checkbox" checked={chosen.has(v.sha256)} readOnly /></td>
                    <td className="videos-name" title={v.rel_path}>
                      {v.rel_path.split('/').pop()}
                      <div className="archive-muted">{v.rel_path.split('/').slice(0, -1).join('/')}</div>
                    </td>
                    <td>{resolution(v.width, v.height)} · {v.codec}</td>
                    <td className="num">{duration(v.duration)}</td>
                    <td className="num">{v.mbps}</td>
                    <td className="num">{size(v.size)}</td>
                    <td className="num">{size(v.estimated_size)}</td>
                    <td className="num">{size(v.size - v.estimated_size)}</td>
                    <td className="num">{v.disks}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {taskId && (
        <>
          <TaskProgress status={status} progress={progress} label="Reduciendo" />
          {isRunning && (
            <button type="button" className="archive-chip" onClick={() => catalogAPI.cancelTask(taskId)}>
              Parar tras el vídeo actual
            </button>
          )}
        </>
      )}
      {error && <p className="dialog-warn-text">{error}</p>}
      {result && (
        <p className="archive-muted">
          {result.pending} listos para revisar, ahorran {size(result.saved_bytes)}
          {result.not_worth > 0 && ` · ${result.not_worth} apenas bajaban de tamaño (se quedan como están)`}
          {result.failed > 0 && ` · ${result.failed} no se han podido reducir`}
        </p>
      )}
    </section>
  );
}

// Step 2: the original and the reduced one side by side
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

const CHOICE_TEXT = { reduced: 'te quedas con el reducido', original: 'te quedas con el original', none: 'borrados los dos' };

// onDecided(shas): those videos are decided; the page drops them at once and refreshes in the background
function Review({ pending, onDecided }) {
  const toast = useToast();
  const [index, setIndex] = useState(0);
  const [busy, setBusy] = useState(null);       // the choice being saved
  const [last, setLast] = useState(null);       // what was saved last, to show it was
  const left = useRef(null);
  const right = useRef(null);
  const video = pending[Math.min(index, pending.length - 1)];

  if (!video) {
    return null;
  }
  const decide = async (keep) => {
    if (keep === 'none' && !window.confirm(
      `¿Borrar «${video.rel_path.split('/').pop()}», las dos versiones?\n\n`
      + 'El reducido se borra de este PC. El original se mueve a la carpeta _papelera de cada disco '
      + 'que lo tenga (en el paso 3), y esa carpeta la vacías tú a mano.',
    )) {
      return;
    }
    setBusy(keep);
    try {
      await catalogAPI.decideVideo(video.original_sha256, keep);
      setLast(`${video.rel_path.split('/').pop()}: ${CHOICE_TEXT[keep]}`);
      onDecided([video.original_sha256]);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede guardar la elección'));
    } finally {
      setBusy(null);
    }
  };
  const acceptAll = async () => {
    if (!window.confirm(`¿Quedarte con la versión reducida de los ${pending.length} vídeos que quedan por revisar?`)) {
      return;
    }
    setBusy('all');
    try {
      const response = await catalogAPI.acceptAllVideos();
      setLast(`${response.data.accepted} vídeos: te quedas con el reducido`);
      onDecided(pending.map((v) => v.original_sha256));
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede guardar la elección'));
    } finally {
      setBusy(null);
    }
  };
  const saving = (keep, label) => (busy === keep ? 'Guardando…' : label);
  // The two players go together: moving the bar, playing or pausing one does the same to the other.
  // Each change on the other player fires its own event, which finds them already equal and stops there.
  const linked = (self, other) => ({
    onSeeking: () => {
      const [a, b] = [self.current, other.current];
      if (a && b && Math.abs(a.currentTime - b.currentTime) > SYNC_TOLERANCE) {
        b.currentTime = a.currentTime;
      }
    },
    onPlay: () => {
      const [a, b] = [self.current, other.current];
      if (a && b && b.paused) {
        b.currentTime = a.currentTime;
        b.play().catch(() => {});
      }
    },
    onPause: () => {
      const b = other.current;
      if (b && !b.paused) {
        b.pause();
      }
    },
  });
  // While playing they drift apart a little: the original leads, the reduced one follows
  const keepTogether = () => {
    const [a, b] = [left.current, right.current];
    if (a && b && !a.paused && Math.abs(a.currentTime - b.currentTime) > DRIFT_TOLERANCE) {
      b.currentTime = a.currentTime;
    }
  };
  const saved = video.original_size - video.reduced_size;

  return (
    <section className="videos-section">
      <h2><span className="videos-step">2</span> Elegir: original o reducido ({pending.length.toLocaleString()} por revisar)</h2>
      {last && <div className="videos-last"><CheckCircle2 size={14} className="dialog-ok" /> Guardado — {last}</div>}
      <div className="videos-bar">
        <span className="videos-name" title={video.rel_path}>
          <strong>{video.rel_path.split('/').pop()}</strong>
          <span className="archive-muted"> · {video.volume}: {video.rel_path.split('/').slice(0, -1).join('/')}</span>
        </span>
        <span>
          <button type="button" className="archive-chip" disabled={index === 0} onClick={() => setIndex(index - 1)}>‹</button>
          <span className="archive-muted"> {Math.min(index, pending.length - 1) + 1} / {pending.length} </span>
          <button type="button" className="archive-chip" disabled={index >= pending.length - 1} onClick={() => setIndex(index + 1)}>›</button>
        </span>
      </div>
      <div className="photo-compare-sides videos-sides" key={video.original_sha256}>
        <div className="photo-side">
          <div className="photo-side-title">Original · {size(video.original_size)}</div>
          <div className="photo-frame">
            {video.connected ? (
              <video ref={left} src={catalogImages.original(video.volume, video.rel_path)} controls preload="metadata"
                poster={catalogImages.thumb(video.original_sha256)} {...linked(left, right)} onTimeUpdate={keepTogether} />
            ) : (
              <img src={catalogImages.thumb(video.original_sha256)} alt="" />
            )}
          </div>
          {!video.connected && <div className="archive-muted">Conecta «{video.volume}» para reproducir el original</div>}
        </div>
        <div className="photo-side">
          <div className="photo-side-title">
            Reducido · {size(video.reduced_size)} <span className="videos-saved">−{Math.round((100 * saved) / video.original_size)}%</span>
          </div>
          <div className="photo-frame">
            {/* Muted: the same sound as the original, which would echo (its own volume control unmutes it) */}
            <video ref={right} src={catalogImages.reducedVideo(video.original_sha256)} controls preload="metadata"
              poster={catalogImages.thumb(video.reduced_sha256)} muted={video.connected} {...linked(right, left)} />
          </div>
        </div>
      </div>
      <div className="videos-actions">
        <span className="archive-muted">
          {resolution(video.width, video.height)} · {duration(video.duration)} · {video.codec} → H.265 ({video.encoder})
        </span>
        <span>
          {video.connected && <span className="archive-muted">Los dos reproductores van a la vez</span>}
          <button
            type="button"
            className="btn btn-secondary videos-delete"
            disabled={!!busy}
            onClick={() => decide('none')}
            title="No quiero este vídeo: el original va a _papelera en todos los discos y el reducido se borra"
          >
            <Trash2 size={16} /> {saving('none', 'Borrar los dos')}
          </button>
          <button type="button" className="btn btn-secondary" disabled={!!busy} onClick={() => decide('original')}>
            {saving('original', 'Quedarme el original')}
          </button>
          <button type="button" className="btn btn-primary" disabled={!!busy} onClick={() => decide('reduced')}>
            {saving('reduced', `Quedarme el reducido (ahorra ${size(saved)})`)}
          </button>
          {pending.length > 1 && (
            <button type="button" className="archive-chip" disabled={!!busy} onClick={acceptAll}>
              {saving('all', `Reducido para los ${pending.length}`)}
            </button>
          )}
        </span>
      </div>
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
        {overview && <Review pending={overview.pending} onDecided={onDecided} />}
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
