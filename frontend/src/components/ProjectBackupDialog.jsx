import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { CheckCircle2, Columns, Film, HardDriveUpload, Trash2, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { diskState, projectState } from '../utils/backupState';
import { formatFileSize } from '../utils/format';
import { isWhatsApp } from '../utils/videos';
import { CopyOutcome, DiskState, fitsOn } from './CatalogCopyDialog';
import './CatalogDialogs.css';

const FINISHED = ['completed', 'failed', 'cancelled'];
const size = (bytes) => formatFileSize(bytes) || '0 B';
const photosOnly = (count) => `${count.toLocaleString()} ${count === 1 ? 'foto' : 'fotos'}`;
const withVideos = (count) => `${count.toLocaleString()} ${count === 1 ? 'archivo' : 'archivos'}`;
// The videos of the discarded Live Photos are counted too
const counter = (discards) => (discards.videos > 0 ? withVideos : photosOnly);

// With two or more backup copies of everything, the project can leave the PC
function Coverage({ coverage, discards }) {
  const { files, none, one, two_or_more: twoOrMore, unreadable, safe } = coverage;
  if (safe) {
    return (
      <p className="dialog-state dialog-state-complete">
        <CheckCircle2 size={14} /> Los {files.toLocaleString()} archivos están en 2 o más discos de backup: el proyecto se puede
        borrar del PC.
        {discards?.on_disks > discards?.marked
          && ' Pero antes decide qué haces con las descartadas que siguen en los discos: sin el proyecto ya no se sabrá cuáles son.'}
      </p>
    );
  }
  return (
    <p className={`dialog-state dialog-state-${projectState(coverage)}`}>
      No borres todavía el proyecto del PC. De sus {files.toLocaleString()} archivos, {none.toLocaleString()} no están en
      ningún disco de backup, {one.toLocaleString()} solo en uno y {twoOrMore.toLocaleString()} en dos o más.
      {unreadable > 0 && ` Otros ${unreadable.toLocaleString()} no se pueden leer.`}
    </p>
  );
}

// Photos discarded in the project after it was sent: the disks still have them until the user says otherwise
function Discards({ discards, connected, chosen, task, disabled, onDiscard }) {
  const { discarded, unknown, kept, favorites, elsewhere, on_disks: onDisks, marked, disks } = discards;
  const photos = counter(discards);
  const untouched = [
    kept > 0 && `${photos(kept)} con una copia idéntica que conservas en el PC`,
    favorites > 0 && `${photos(favorites)} que en el archivo son favoritas`,
    elsewhere > 0 && `${photos(elsewhere)} que también están en otras carpetas de los discos (decídelo en «Catálogo del archivo»)`,
  ].filter(Boolean);
  if (onDisks === 0 && untouched.length === 0 && unknown === 0) {
    return null;
  }
  const now = chosen.filter((disk) => disks[disk] > 0);
  return (
    <div className={`dialog-plan ${onDisks > 0 ? 'dialog-state-partial' : ''}`}>
      <div className="dialog-plan-head">
        <strong>
          En el PC has descartado {photos(discarded)}
          {onDisks > 0 && `: ${onDisks.toLocaleString()} ${onDisks === 1 ? 'sigue' : 'siguen'} en los discos de backup`}
        </strong>
      </div>
      <ul>
        {Object.entries(disks).map(([disk, count]) => (
          <li key={disk}>
            {disk}: {photos(count)}
            {!connected.includes(disk) && ' (sin conectar: conéctalo y vuelve a abrir esta ventana para limpiarlo)'}
          </li>
        ))}
        {untouched.map((text) => <li key={text} className="archive-muted">No se tocan: {text}</li>)}
        {unknown > 0 && (
          <li className="archive-muted">
            Sin comprobar: {photos(unknown)} que ya no {unknown === 1 ? 'está' : 'están'} en <code>cancellate</code>
          </li>
        )}
      </ul>
      {task.isRunning ? (
        <div className="dialog-progress">
          <div className="review-progress"><span style={{ width: `${task.progress}%` }} /></div>
          <span className="archive-muted">Moviéndolas a la papelera de los discos… {task.progress}%</span>
        </div>
      ) : now.length > 0 ? (
        <button type="button" className="btn btn-secondary dialog-discard" disabled={disabled} onClick={() => onDiscard(now)}>
          <Trash2 size={16} /> Descartarlas también en {now.join(' y ')}
        </button>
      ) : onDisks > 0 && marked === onDisks && (
        <span className="archive-muted">Ya están descartadas en el archivo: solo falta limpiar esos discos.</span>
      )}
    </div>
  );
}

function DiscardOutcome({ result }) {
  return (
    <div className="dialog-result">
      <div>
        <CheckCircle2 size={14} className="dialog-ok" /> {withVideos(result.trashed)} a la carpeta <code>_papelera</code> de los
        discos. Para recuperar el espacio, vacíala en «Liberar espacio».
      </div>
      {result.cancelled && <div className="dialog-warn-text">Parado antes de terminar: vuelve a pulsar el botón para seguir.</div>}
      {result.error_count > 0 && (
        <details>
          <summary className="dialog-warn-text">{result.error_count.toLocaleString()} no se han podido mover</summary>
          {result.errors.map((e) => <div key={e.path} className="archive-muted">{e.path}: {e.error}</div>)}
        </details>
      )}
    </div>
  );
}

function DiskPlan({ plan }) {
  return (
    <ul>
      <li>
        {plan.files === 0
          ? 'Nada que copiar'
          : `${plan.files.toLocaleString()} archivos por copiar, ${size(plan.bytes)}`}
        {plan.present > 0 && ` · ${plan.present.toLocaleString()} ya están en este disco`}
        <span className={fitsOn(plan) ? 'archive-muted' : 'dialog-warn-text'}>
          {' '}· {size(plan.free)} libres{!fitsOn(plan) && ': no cabe'}
        </span>
      </li>
      {plan.register > 0 && (
        <li>{plan.register.toLocaleString()} están en esa carpeta pero no en el catálogo: se comprueban y se anotan, no se copian otra vez</li>
      )}
      {plan.renamed > 0 && (
        <li className="dialog-warn-text">
          {plan.renamed.toLocaleString()} llevarán «(2)» en el nombre: allí ya hay un archivo distinto que se llama igual
        </li>
      )}
      {plan.new_folders.length > 0 && (
        <li>
          Carpetas nuevas: {plan.new_folders.slice(0, 6).join(', ')}
          {plan.new_folders.length > 6 && ` y ${plan.new_folders.length - 6} más`}
        </li>
      )}
      {Object.entries(plan.skipped).map(([reason, count]) => (
        <li key={reason} className="archive-muted">No se copian: {count.toLocaleString()} — {reason}</li>
      ))}
    </ul>
  );
}

// Heavy videos, or reduced ones still to choose: once sent, the disks would have the big ones
function HeavyVideosNotice({ folderId, onClose }) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [videos, setVideos] = useState(null);

  useEffect(() => {
    let current = true;
    Promise.all([catalogAPI.projectVideos(folderId), catalogAPI.projectVideoCandidates(folderId)])
      .then(([overview, candidates]) => current && setVideos({
        pending: overview.data.pending.length,
        heavy: candidates.data.videos.filter((v) => !isWhatsApp(v.rel_path)),
      }))
      .catch(() => {});   // only a suggestion: the project can be sent all the same
    return () => {
      current = false;
    };
  }, [folderId]);

  if (!videos || (videos.pending === 0 && videos.heavy.length === 0)) {
    return null;
  }
  const saves = videos.heavy.reduce((sum, v) => sum + v.size - v.estimated_size, 0);
  const page = `/videos/${folderId}`;
  return (
    <div className="dialog-plan dialog-state-partial">
      <div className="dialog-plan-head"><strong>Antes de enviarlo: los vídeos</strong></div>
      <ul>
        {videos.pending > 0 && (
          <li>{videos.pending.toLocaleString()} ya reducidos esperan a que elijas; si lo envías ahora, irán los originales</li>
        )}
        {videos.heavy.length > 0 && (
          <li>{videos.heavy.length.toLocaleString()} son pesados: reducidos, ahorrarías unos {size(saves)} en cada disco</li>
        )}
      </ul>
      <button
        type="button"
        className="btn btn-secondary dialog-discard"
        onClick={() => (pathname === page ? onClose() : navigate(page))}
      >
        <Film size={16} /> {videos.heavy.length > 0 ? 'Reducir los vídeos' : 'Elegir los vídeos'}
      </button>
    </div>
  );
}

// What some disk already has may not be needed in the project: to be looked at beside its copy
function AlreadyThere({ folderId, coverage, onClose }) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const there = coverage.one + coverage.two_or_more;
  if (there === 0) {
    return null;
  }
  const page = `/in-backup/${folderId}`;
  return (
    <div className="dialog-plan">
      <span>
        {there.toLocaleString()} {there === 1 ? 'archivo del proyecto ya está' : 'archivos del proyecto ya están'} en
        algún disco de backup. Puedes ver cada uno al lado de su copia y quitar del proyecto los que no necesites.
      </span>
      <button
        type="button"
        className="btn btn-secondary dialog-discard"
        onClick={() => (pathname === page ? onClose() : navigate(page))}
      >
        <Columns size={16} /> Revisar los que ya están
      </button>
    </div>
  );
}

// Copies a project of the PC to the backup disks: what each one lacks, into a folder that can be changed
function ProjectBackupDialog({ folderId, name, onClose }) {
  const [volumes, setVolumes] = useState(null);
  const [chosen, setChosen] = useState([]);
  const [paths, setPaths] = useState({});      // disk -> folder as typed; as suggested until it is changed
  const [plan, setPlan] = useState(null);
  const [requestError, setRequestError] = useState(null);
  const check = useBackgroundTask();
  const copy = useBackgroundTask();
  const trash = useBackgroundTask();
  const { setTaskId: setCheckId } = check;
  const checkId = useRef(null);
  const open = useRef(true);
  const recheckRef = useRef(() => {});

  // What each disk lacks. It reads the whole project the first time, so it is a background task too.
  const lookAt = useCallback(async (targets) => {
    setPlan(null);
    setRequestError(null);
    if (checkId.current) {
      catalogAPI.cancelTask(checkId.current).catch(() => {});
      checkId.current = null;
    }
    try {
      const response = await catalogAPI.projectPlan(folderId, targets);
      if (!open.current) {
        catalogAPI.cancelTask(response.data.task_id).catch(() => {});
        return;
      }
      checkId.current = response.data.task_id;
      setCheckId(response.data.task_id);
    } catch (err) {
      setRequestError(apiErrorMessage(err, 'No se puede calcular qué hay que copiar'));
    }
  }, [folderId, setCheckId]);

  useEffect(() => {
    open.current = true;
    let cancelled = false;
    catalogAPI.volumes(true)
      .then((response) => {
        if (cancelled) {
          return;
        }
        const backups = response.data.filter((v) => v.role !== 'trabajo');
        const connected = backups.filter((v) => v.connected).map((v) => v.name);
        setVolumes(backups);
        setChosen(connected);
        if (connected.length > 0) {
          lookAt(connected.map((volume) => ({ volume })));
        }
      })
      .catch((err) => !cancelled && setRequestError(apiErrorMessage(err, 'No se pueden leer los discos de backup')));
    return () => {
      cancelled = true;
      open.current = false;
      if (checkId.current) {
        catalogAPI.cancelTask(checkId.current).catch(() => {});
        checkId.current = null;
      }
    };
  }, [lookAt]);

  useEffect(() => {
    if (check.status === 'completed' && check.result?.plans) {
      checkId.current = null;
      setPlan(check.result);
      setPaths(Object.fromEntries(check.result.plans.map((p) => [p.target, p.folder])));
    }
  }, [check.status, check.result]);

  // Discarded on the disks: look again at what each one has
  useEffect(() => {
    if (FINISHED.includes(trash.status)) {
      recheckRef.current();
    }
  }, [trash.status]);

  const connected = (volumes || []).filter((v) => v.connected).map((v) => v.name);
  const planOf = Object.fromEntries((plan?.plans || []).map((p) => [p.target, p]));
  const changed = connected.some((disk) => planOf[disk] && paths[disk] !== planOf[disk].folder);
  const sending = chosen.map((disk) => planOf[disk]).filter(Boolean);
  const files = sending.reduce((sum, p) => sum + p.files, 0);
  const bytes = sending.reduce((sum, p) => sum + p.bytes, 0);
  const tooBig = sending.filter((p) => !fitsOn(p)).map((p) => p.target);
  const finished = FINISHED.includes(copy.status);
  const started = !!copy.taskId;
  const error = requestError || copy.error || trash.error || (!started && check.error);
  const busy = copy.isRunning || trash.isRunning;
  // How much of the project each disk has: as it was found and, after copying, as it is now
  const coverage = (finished && copy.result?.coverage) || plan?.coverage;
  const checking = !plan && !error && connected.length > 0;

  const recheck = () => lookAt(connected.map((volume) => ({ volume, path: paths[volume] || null })));
  recheckRef.current = recheck;

  const discardOnDisks = async (disks) => {
    const photos = counter(plan.discards);
    if (!window.confirm(`¿Descartar también en ${disks.join(' y ')} las fotos que descartaste en este proyecto`
      + `${plan.discards.videos > 0 ? ' (con los vídeos de sus Live Photos)' : ''}?\n\n`
      + `${disks.map((disk) => `${disk}: ${photos(plan.discards.disks[disk])}`).join('\n')}\n\n`
      + 'Se mueven a la carpeta _papelera de cada disco; no se borran.')) {
      return;
    }
    setRequestError(null);
    try {
      const response = await catalogAPI.projectDiscard(folderId, disks.map((volume) => ({ volume })));
      trash.setTaskId(response.data.task_id);
    } catch (err) {
      setRequestError(apiErrorMessage(err, 'No se han podido descartar en los discos'));
    }
  };

  const start = async () => {
    setRequestError(null);
    try {
      const response = await catalogAPI.projectRun(
        folderId, sending.map((p) => ({ volume: p.target, path: p.folder })),
      );
      copy.setTaskId(response.data.task_id);
    } catch (err) {
      setRequestError(apiErrorMessage(err, 'No se puede empezar la copia'));
    }
  };

  return (
    <div className="dialog-backdrop" onClick={busy ? undefined : onClose} role="dialog" aria-modal="true">
      <div className="dialog" onClick={(e) => e.stopPropagation()}>
        <div className="dialog-head">
          <h3><HardDriveUpload size={18} /> Enviar «{name}» a los discos de backup</h3>
          {!busy && (
            <button type="button" className="archive-chip" onClick={onClose} aria-label="Cerrar"><X size={16} /></button>
          )}
        </div>

        <div className="dialog-body">
          <p className="archive-muted">
            Cada disco recibe las fotos originales, los vídeos y los demás archivos del proyecto que aún no tiene en
            ninguna carpeta. No se envían las miniaturas, las versiones web ni las fotos descartadas. Cada copia se relee, se comprueba y se anota en el catálogo del archivo;
            al enviar, en los discos no se sobrescribe ni se borra nada, y en el PC no cambia nada.
          </p>

          {!started && <HeavyVideosNotice folderId={folderId} onClose={onClose} />}
          {volumes?.length === 0 && (
            <p className="dialog-warn-text">Todavía no hay ningún disco de backup catalogado: escanea uno antes (en «Catálogo del archivo»).</p>
          )}
          {(volumes || []).map((v) => {
            const present = coverage?.files > 0 ? coverage.disks?.[v.name] : undefined;
            const [state, label] = present === undefined ? [] : diskState(present, coverage);
            return (
              <div key={v.name} className={`dialog-plan ${state ? `dialog-state-${state}` : ''}`}>
                <label className="archive-check dialog-target">
                  <input
                    type="checkbox"
                    checked={chosen.includes(v.name)}
                    disabled={!v.connected || started || busy}
                    onChange={() => setChosen((current) => (
                      current.includes(v.name) ? current.filter((n) => n !== v.name) : [...current, v.name]
                    ))}
                  />
                  <strong>{v.name}</strong> <DiskState volume={v} />
                  {state && (
                    <span
                      className="dialog-state-label"
                      title={v.connected ? undefined : 'Según el último escaneo de este disco'}
                    >
                      {label}: {present.toLocaleString()} de {coverage.files.toLocaleString()}
                      {!v.connected && ' (último escaneo)'}
                    </span>
                  )}
                </label>
                {v.connected && planOf[v.name] && chosen.includes(v.name) && (
                  <>
                    <label className="dialog-field">
                      <span className="archive-muted">Carpeta en este disco</span>
                      <input
                        type="text"
                        className="input"
                        value={paths[v.name] ?? ''}
                        disabled={started || busy}
                        onChange={(e) => setPaths((current) => ({ ...current, [v.name]: e.target.value }))}
                        onKeyDown={(e) => e.key === 'Enter' && changed && recheck()}
                      />
                    </label>
                    {!started && <DiskPlan plan={planOf[v.name]} />}
                  </>
                )}
                {!v.connected && state !== 'complete' && <span className="archive-muted">Conéctalo y vuelve a abrir esta ventana para enviarle también el proyecto.</span>}
              </div>
            );
          })}

          {!volumes && !error && <p className="archive-muted">Mirando los discos…</p>}
          {checking && volumes && (
            <div className="dialog-progress">
              <div className="review-progress"><span style={{ width: `${check.progress}%` }} /></div>
              <span className="archive-muted">Leyendo el proyecto y comparándolo con los discos… {check.progress}%</span>
            </div>
          )}
          {plan && !started && !busy && <AlreadyThere folderId={folderId} coverage={plan.coverage} onClose={onClose} />}
          {plan?.favorites > 0 && !started && (
            <p className="archive-muted">
              Sus {plan.favorites.toLocaleString()} favoritas también serán favoritas en el archivo.
            </p>
          )}
          {plan?.other_projects.length > 0 && (
            <p className="dialog-warn-text">
              No se incluyen, porque son proyectos aparte: {plan.other_projects.join(', ')}. Envíalos por separado.
            </p>
          )}
          {plan?.discards && !started && (
            <Discards
              discards={plan.discards}
              connected={connected}
              chosen={chosen}
              task={trash}
              disabled={busy}
              onDiscard={discardOnDisks}
            />
          )}
          {trash.result && !started && <DiscardOutcome result={trash.result} />}
          {plan && !started && <Coverage coverage={plan.coverage} discards={plan.discards} />}

          {started && (
            <div className="dialog-progress">
              <div className="review-progress"><span style={{ width: `${copy.progress}%` }} /></div>
              <span className="archive-muted">
                {copy.status === 'completed' ? 'Terminado' : copy.status === 'failed' ? 'Ha fallado'
                  : copy.status === 'cancelled' ? 'Parado' : `Copiando… ${copy.progress}%`}
              </span>
            </div>
          )}
          {error && <p className="dialog-warn-text">{error}</p>}
          {copy.result && <CopyOutcome result={copy.result} again="vuelve a enviarlo" />}
          {finished && copy.result?.coverage && <Coverage coverage={copy.result.coverage} discards={copy.result.discards} />}
        </div>

        <div className="dialog-foot">
          {!started && tooBig.length > 0 && (
            <span className="dialog-warn-text">No cabe en {tooBig.join(' ni en ')}: desmárcalo o haz sitio</span>
          )}
          {!started && volumes?.length > 0 && connected.length === 0 && (
            <span className="dialog-warn-text">Conecta un disco de backup</span>
          )}
          {copy.isRunning ? (
            <button type="button" className="btn btn-secondary" onClick={() => catalogAPI.cancelTask(copy.taskId)}>
              Parar tras el archivo actual
            </button>
          ) : started && (finished || copy.error) ? (
            <button type="button" className="btn btn-primary" onClick={onClose}>Cerrar</button>
          ) : changed || (error && !started && connected.length > 0) ? (
            <button type="button" className="btn btn-primary" disabled={busy} onClick={recheck}>Volver a comprobar</button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!plan || started || busy || files === 0 || tooBig.length > 0}
              onClick={start}
            >
              {plan && files === 0 ? 'Nada que enviar' : `Enviar ${files.toLocaleString()} archivos (${size(bytes)})`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default ProjectBackupDialog;
