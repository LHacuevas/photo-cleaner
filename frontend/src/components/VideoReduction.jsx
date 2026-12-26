import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, ArrowUp, CheckCircle2, Film, Trash2 } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { useToast } from './Toast';
import { duration, isWhatsApp, resolution, size } from '../utils/videos';

// Seconds two linked players may differ by: a seek closer than this is the echo of the other's
const SYNC_TOLERANCE = 0.15;
const DRIFT_TOLERANCE = 0.3;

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

export function TaskProgress({ status, progress, label }) {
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

// The heavy videos found (null: none looked for yet), the ones to reduce ticked, and how the task goes.
// `task` is a useBackgroundTask of the page; onStart(shas) starts it. onKeep(shas), if given: those stay as they are
export function HeavyVideos({ found, task, onStart, onKeep, emptyText, showDisks = false }) {
  const { taskId, status, progress, isRunning, error, result } = task;
  const [chosen, setChosen] = useState(new Set());
  const [sort, setSort] = useState({ key: 'saves', descending: true });
  const [hideWhatsApp, setHideWhatsApp] = useState(true);
  const columns = COLUMNS.filter((column) => showDisks || column.key !== 'disks');

  useEffect(() => {
    setChosen(new Set((found || []).map((v) => v.sha256)));
  }, [found]);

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
  const work = selected.reduce((sum, v) => sum + v.duration * Math.max(1, v.fps / 30), 0);   // slow motion takes longer

  return (
    <>
      {found && found.length === 0 && <p className="archive-muted">{emptyText}</p>}
      {found && found.length > 0 && (
        <>
          <div className="videos-bar">
            <span>
              <strong>{selected.length.toLocaleString()}</strong> de {sorted.length.toLocaleString()} vídeos ·
              {' '}{size(bytes)} → unos {size(bytes - saves)} · <strong>ahorra unos {size(saves)}</strong>
              <span className="archive-muted"> · {duration(seconds)} de vídeo, unos {duration(work / 3)} en reducirlos</span>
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
              {onKeep && (
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={!selected.length || isRunning}
                  onClick={() => onKeep(selected.map((v) => v.sha256))}
                  title="Ya son los que quieres: no se reducen y no se vuelven a ofrecer"
                >
                  Dejar {selected.length.toLocaleString()} como {selected.length === 1 ? 'está' : 'están'}
                </button>
              )}
              <button
                type="button"
                className="btn btn-primary"
                disabled={!selected.length || isRunning || !!taskId && !['completed', 'failed', 'cancelled'].includes(status)}
                onClick={() => onStart(selected.map((v) => v.sha256))}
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
                  {columns.map((column) => (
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
                    <td>{resolution(v.width, v.height)} · {v.codec}{v.fps > 100 && ` · cámara lenta (${v.fps} fps)`}</td>
                    <td className="num">{duration(v.duration)}</td>
                    <td className="num">{v.mbps}</td>
                    <td className="num">{size(v.size)}</td>
                    <td className="num">{size(v.estimated_size)}</td>
                    <td className="num">{size(v.size - v.estimated_size)}</td>
                    {showDisks && <td className="num">{v.disks}</td>}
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
    </>
  );
}

const CHOICE_TEXT = { reduced: 'te quedas con el reducido', original: 'te quedas con el original', none: 'borrados los dos' };

// onDecided(shas): those videos are decided; the page drops them at once and refreshes in the background
// decide(video, keep) and acceptAll(videos) save it: the videos may be on the disks or in a project of the PC
export function ReviewVideos({ pending, decide: save, acceptAll: saveAll, originalUrl, place, deleteText, missingText, onDecided }) {
  const toast = useToast();
  const [index, setIndex] = useState(0);
  const [busy, setBusy] = useState(null);       // the choice being saved
  const [last, setLast] = useState(null);       // what was saved last, to show it was
  const left = useRef(null);
  const right = useRef(null);
  const [attempt, setAttempt] = useState(0);    // new players after a choice that failed
  const video = pending[Math.min(index, pending.length - 1)];

  if (!video) {
    return null;
  }
  // Windows does not move a file that is open: the players let go of theirs before the choice is applied
  const release = () => [left.current, right.current].forEach((player) => {
    if (player) {
      player.pause();
      player.removeAttribute('src');
      player.load();
    }
  });
  const decide = async (keep) => {
    if (keep === 'none' && !window.confirm(
      `¿Borrar «${video.rel_path.split('/').pop()}», las dos versiones?\n\n`
      + deleteText,
    )) {
      return;
    }
    setBusy(keep);
    release();
    try {
      await save(video, keep);
      setLast(`${video.rel_path.split('/').pop()}: ${CHOICE_TEXT[keep]}`);
      onDecided([video.original_sha256]);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede guardar la elección'));
      setAttempt((n) => n + 1);
    } finally {
      setBusy(null);
    }
  };
  const acceptAll = async () => {
    if (!window.confirm(`¿Quedarte con la versión reducida de los ${pending.length} vídeos que quedan por revisar?`)) {
      return;
    }
    setBusy('all');
    release();
    try {
      const { accepted, error } = await saveAll(pending);
      setLast(`${accepted.length} vídeos: te quedas con el reducido`);
      onDecided(accepted);
      if (error) {
        throw error;
      }
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede guardar la elección'));
      setAttempt((n) => n + 1);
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
  const where = place(video) + video.rel_path.split('/').slice(0, -1).join('/');

  return (
    <section className="videos-section">
      <h2><span className="videos-step">2</span> Elegir: original o reducido ({pending.length.toLocaleString()} por revisar)</h2>
      {last && <div className="videos-last"><CheckCircle2 size={14} className="dialog-ok" /> Guardado — {last}</div>}
      <div className="videos-bar">
        <span className="videos-name" title={video.rel_path}>
          <strong>{video.rel_path.split('/').pop()}</strong>
          {where && <span className="archive-muted"> · {where}</span>}
        </span>
        <span>
          <button type="button" className="archive-chip" disabled={index === 0} onClick={() => setIndex(index - 1)}>‹</button>
          <span className="archive-muted"> {Math.min(index, pending.length - 1) + 1} / {pending.length} </span>
          <button type="button" className="archive-chip" disabled={index >= pending.length - 1} onClick={() => setIndex(index + 1)}>›</button>
        </span>
      </div>
      <div className="photo-compare-sides videos-sides" key={`${video.original_sha256} ${attempt}`}>
        <div className="photo-side">
          <div className="photo-side-title">Original · {size(video.original_size)}</div>
          <div className="photo-frame">
            {video.connected ? (
              <video ref={left} src={originalUrl(video)} controls preload="metadata"
                poster={catalogImages.thumb(video.original_sha256)} {...linked(left, right)} onTimeUpdate={keepTogether} />
            ) : (
              <img src={catalogImages.thumb(video.original_sha256)} alt="" />
            )}
          </div>
          {!video.connected && <div className="archive-muted">{typeof missingText === 'function' ? missingText(video) : missingText}</div>}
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
            title={`No quiero este vídeo. ${deleteText}`}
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
