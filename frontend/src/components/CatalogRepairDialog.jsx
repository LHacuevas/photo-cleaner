import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, Wrench, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import './CatalogDialogs.css';

const LISTED = 100;
const SITUATION = { empty: 'vacío (0 bytes)', damaged: 'no se abre', unreadable: 'no se puede leer' };

function DiskState({ volume }) {
  return volume?.connected ? (
    <span className="dialog-ok"><CheckCircle2 size={14} /> conectado ({volume.root})</span>
  ) : (
    <span className="dialog-warn"><AlertTriangle size={14} /> sin conectar</span>
  );
}

// Empty or damaged files of a folder: bring the good copy from another disk, or clean them up
// kind / kindLabel: only the photos, videos or other files of the folder (the filter of Compare)
function CatalogRepairDialog({ disk, folder, folderName, defaultSource, volumes, kind, kindLabel, onClose, onDone }) {
  const [source, setSource] = useState(defaultSource);
  const [setAside, setSetAside] = useState(false);
  const [plan, setPlan] = useState(null);
  const [planError, setPlanError] = useState(null);
  const [startError, setStartError] = useState(null);
  const [showFiles, setShowFiles] = useState(false);
  const { setTaskId, taskId, status, progress, isRunning, error, result } = useBackgroundTask();

  const byName = Object.fromEntries(volumes.map((v) => [v.name, v]));
  const others = volumes.filter((v) => v.name !== disk);

  useEffect(() => {
    let cancelled = false;
    catalogAPI.repairPlan(disk, source, folder, setAside, kind)
      .then((response) => !cancelled && setPlan(response.data))
      .catch((err) => !cancelled && setPlanError(apiErrorMessage(err, 'No se puede calcular la reparación')));
    return () => {
      cancelled = true;
    };
  }, [disk, source, folder, setAside, kind]);

  const reload = (change) => {
    setPlan(null);
    setPlanError(null);
    change();
  };

  const start = async () => {
    setStartError(null);
    try {
      const response = await catalogAPI.repairRun(disk, source, folder, setAside, kind);
      setTaskId(response.data.task_id);
    } catch (err) {
      setStartError(apiErrorMessage(err, 'No se puede empezar la reparación'));
    }
  };

  const finished = ['completed', 'failed', 'cancelled'].includes(status);
  const work = plan ? plan.repairs + plan.intact_elsewhere + plan.set_aside + plan.deletes : 0;
  const needed = [disk, ...(plan?.repairs ? [source] : [])];
  const disconnected = needed.filter((name) => !byName[name]?.connected);
  const empties = plan ? plan.unrecoverable_empty : 0;
  const damaged = plan ? plan.unrecoverable_count - plan.unrecoverable_empty : 0;
  const close = () => {
    if (finished) {
      onDone();
    }
    onClose();
  };

  return (
    <div className="dialog-backdrop" onClick={isRunning ? undefined : close} role="dialog" aria-modal="true">
      <div className="dialog" onClick={(e) => e.stopPropagation()}>
        <div className="dialog-head">
          <h3><Wrench size={18} /> Reparar {kind ? `${kindLabel} de ` : ''}«{folderName}» en {disk}</h3>
          {!isRunning && <button type="button" className="archive-chip" onClick={close} aria-label="Cerrar"><X size={16} /></button>}
        </div>

        <div className="dialog-body">
          <p className="archive-muted">
            Los archivos vacíos o dañados de esta carpeta (y de sus subcarpetas) se sustituyen por la copia buena de otro
            disco: el archivo con el mismo nombre en la carpeta que se corresponde con esta. El archivo roto se mueve
            a <code>_dañados</code> en {disk}, nunca se borra.
            {kind && <strong> Solo {kindLabel}, como en el filtro de la comparación.</strong>}
          </p>

          <div className="dialog-disks">
            <div><span className="archive-muted">Reparar</span> <strong>{disk}</strong> <DiskState volume={byName[disk]} /></div>
            <div>
              <span className="archive-muted">Copias buenas de</span>
              <select
                className="input"
                value={source}
                disabled={!!taskId}
                onChange={(e) => reload(() => setSource(e.target.value))}
              >
                {others.map((v) => <option key={v.name} value={v.name}>{v.name}</option>)}
              </select>
              <DiskState volume={byName[source]} />
            </div>
          </div>

          {planError && <p className="dialog-warn-text">{planError}</p>}
          {!plan && !planError && <p className="archive-muted">Buscando copias buenas…</p>}
          {plan && (
            <div className="dialog-plan">
              <ul>
                <li>
                  <strong>{plan.repairs.toLocaleString()}</strong> se sustituyen por la copia buena de {plan.source}
                  {plan.repairs > 0 && ` (${formatFileSize(plan.bytes)})`}
                </li>
                {plan.intact_elsewhere > 0 && (
                  <li>
                    {plan.intact_elsewhere.toLocaleString()} son copias rotas de más de fotos que {disk} ya tiene
                    enteras en otra carpeta: solo se mueven a <code>_dañados</code>
                  </li>
                )}
                <li className={plan.unrecoverable_count ? 'dialog-warn-text' : 'archive-muted'}>
                  {plan.unrecoverable_count.toLocaleString()} no tienen copia buena en {plan.source}
                  {plan.unrecoverable_count > 0 && ': búscalas en otro disco, en el móvil o en la nube'}
                </li>
              </ul>
              {plan.unrecoverable_count > 0 && (
                <label className="archive-check">
                  <input
                    type="checkbox"
                    checked={setAside}
                    disabled={!!taskId}
                    onChange={(e) => reload(() => setSetAside(e.target.checked))}
                  />
                  <span>
                    Limpiarlos: borrar los {empties.toLocaleString()} vacíos, en los que no hay nada que perder, y
                    mover los {damaged.toLocaleString()} dañados a <code>_dañados</code> (pueden conservar
                    parte de la foto). Cuando hayas mirado <code>_dañados</code>, puedes borrarla tú.
                  </span>
                </label>
              )}
              {(plan.actions.length > 0 || plan.unrecoverable.length > 0) && (
                <button type="button" className="archive-chip" onClick={() => setShowFiles((v) => !v)}>
                  {showFiles ? 'Ocultar los archivos' : 'Ver los archivos'}
                </button>
              )}
              {showFiles && (
                <div className="dialog-actions-list">
                  {plan.actions.filter((a) => a.kind === 'replace_damaged').map((a) => (
                    <div key={a.target_path}>
                      {a.target_path} <span className="archive-muted">← {a.source_path}</span>
                    </div>
                  ))}
                  {plan.unrecoverable.slice(0, LISTED).map((f) => (
                    <div key={f.path} className="archive-muted">
                      {f.path} — {SITUATION[f.situation] || f.situation}, sin copia buena
                    </div>
                  ))}
                  {plan.unrecoverable_count > LISTED && (
                    <div className="archive-muted">… y {plan.unrecoverable_count - LISTED} más sin copia buena</div>
                  )}
                </div>
              )}
            </div>
          )}

          {taskId && (
            <div className="dialog-progress">
              <div className="review-progress"><span style={{ width: `${progress}%` }} /></div>
              <span className="archive-muted">
                {status === 'completed' ? 'Terminado' : status === 'failed' ? 'Ha fallado' : status === 'cancelled' ? 'Cancelado' : `Reparando… ${progress}%`}
              </span>
            </div>
          )}
          {(error || startError) && <p className="dialog-warn-text">{error || startError}</p>}
          {result && Object.entries(result.targets).map(([name, r]) => (
            <div key={name} className="dialog-result">
              <div>
                <CheckCircle2 size={14} className="dialog-ok" /> {name}: {r.replaced_damaged} reparados,
                {' '}{r.set_aside} movidos a _dañados, {r.deleted} archivos vacíos borrados
              </div>
              {result.error_count > 0 && (
                <details>
                  <summary className="dialog-warn-text">{result.error_count} no se han podido hacer</summary>
                  {result.errors.map((e) => <div key={e.path} className="archive-muted">{e.path}: {e.error}</div>)}
                </details>
              )}
            </div>
          ))}
        </div>

        <div className="dialog-foot">
          {disconnected.length > 0 && !taskId && (
            <span className="dialog-warn-text">Conecta {disconnected.join(' y ')}</span>
          )}
          {isRunning ? (
            <button type="button" className="btn btn-secondary" onClick={() => catalogAPI.cancelTask(taskId)}>
              Parar tras el archivo actual
            </button>
          ) : finished ? (
            <button type="button" className="btn btn-primary" onClick={close}>Cerrar</button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!plan || work === 0 || disconnected.length > 0}
              onClick={start}
            >
              {work === 0 ? 'Nada que reparar' : `Reparar ${work.toLocaleString()} archivos`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default CatalogRepairDialog;
