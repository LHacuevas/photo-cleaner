import { useState } from 'react';
import { RefreshCw, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import { CopyOutcome, DiskState, PlanSummary, fitsOn } from './CatalogCopyDialog';
import './CatalogDialogs.css';

const BOTH = 'both';
const GIVES = 'gives';
const FAVORITES = 'favorites';
const OUT = 'out';
const ROLES = [
  [BOTH, 'Da y recibe'],
  [FAVORITES, 'Da, y recibe solo favoritas'],
  [GIVES, 'Solo da'],
  [OUT, 'No participa'],
];

// Every connected backup disk takes part; the PC and the unplugged disks are left out
function initialRoles(volumes) {
  return Object.fromEntries(volumes.map((v) => [v.name, v.connected && v.role !== 'trabajo' ? BOTH : OUT]));
}

// Each disk gets what it lacks of the others, each photo taken once, from the first disk that has it
function CatalogSyncDialog({ volumes, onClose, onDone }) {
  const [roles, setRoles] = useState(() => initialRoles(volumes));
  const [reference, setReference] = useState(() => volumes.find((v) => initialRoles(volumes)[v.name] !== OUT)?.name);
  const [conflicts, setConflicts] = useState(false);
  const [plan, setPlan] = useState(null);
  const [planning, setPlanning] = useState(false);
  const [planError, setPlanError] = useState(null);
  const [startError, setStartError] = useState(null);
  const { setTaskId, taskId, status, progress, isRunning, error, result } = useBackgroundTask();

  const taking = volumes.filter((v) => roles[v.name] !== OUT).map((v) => v.name);
  const ref = taking.includes(reference) ? reference : taking[0];
  const sources = ref ? [ref, ...taking.filter((name) => name !== ref)] : [];
  const targets = volumes.filter((v) => [BOTH, FAVORITES].includes(roles[v.name])).map((v) => v.name);
  const favoritesOnly = volumes.filter((v) => roles[v.name] === FAVORITES).map((v) => v.name);
  const disconnected = volumes.filter((v) => roles[v.name] !== OUT && !v.connected).map((v) => v.name);
  const ready = sources.length >= 2 && targets.length > 0;

  const change = (update) => {
    setPlan(null);
    setPlanError(null);
    update();
  };

  const workOut = async () => {
    setPlanning(true);
    setPlanError(null);
    try {
      const response = await catalogAPI.syncPlan(sources, targets, conflicts, favoritesOnly);
      setPlan(response.data);
    } catch (err) {
      setPlanError(apiErrorMessage(err, 'No se puede calcular qué le falta a cada disco'));
    } finally {
      setPlanning(false);
    }
  };

  const start = async () => {
    setStartError(null);
    try {
      const response = await catalogAPI.syncRun(sources, targets, conflicts, favoritesOnly);
      setTaskId(response.data.task_id);
    } catch (err) {
      setStartError(apiErrorMessage(err, 'No se puede empezar la sincronización'));
    }
  };

  const finished = ['completed', 'failed', 'cancelled'].includes(status);
  const files = plan ? plan.plans.reduce((sum, p) => sum + p.files, 0) : 0;
  const bytes = plan ? plan.plans.reduce((sum, p) => sum + p.bytes, 0) : 0;
  const hasChanges = Object.keys(plan?.changes || {}).length > 0;
  const tooBig = plan ? plan.plans.filter((p) => !fitsOn(p)).map((p) => p.target) : [];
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
          <h3><RefreshCw size={18} /> Sincronizar los discos de backup</h3>
          {!isRunning && <button type="button" className="archive-chip" onClick={close} aria-label="Cerrar"><X size={16} /></button>}
        </div>

        <div className="dialog-body">
          <p className="archive-muted">
            Cada disco que recibe obtiene todo lo que le falta de los demás, discos enteros, en la carpeta que se corresponde
            con la de origen. Cada foto se copia una vez, del primer disco que la tiene, y de dos versiones de una foto
            solo la más grande. Cada copia se relee y se comprueba; no se sobrescribe ni se borra nada.
          </p>

          <div className="dialog-disks">
            {volumes.map((v) => (
              <div key={v.name}>
                <strong>{v.name}</strong>
                <select
                  className="input"
                  value={roles[v.name]}
                  disabled={!!taskId}
                  onChange={(e) => change(() => setRoles((current) => ({ ...current, [v.name]: e.target.value })))}
                  aria-label={`Qué hace ${v.name}`}
                >
                  {ROLES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
                {roles[v.name] !== OUT && (
                  <label className="archive-check dialog-target" title="Las carpetas nuevas se organizan como en este disco">
                    <input
                      type="radio"
                      name="sync-reference"
                      checked={ref === v.name}
                      disabled={!!taskId}
                      onChange={() => change(() => setReference(v.name))}
                    />
                    carpetas de referencia
                  </label>
                )}
                <DiskState volume={v} />
              </div>
            ))}
          </div>
          <p className="archive-muted">
            «Solo da»: un disco demasiado pequeño o en mal estado pasa a los demás lo que solo tiene él, y no recibe nada.
            «Da, y recibe solo favoritas»: un disco pequeño recibe las fotos y vídeos marcados como favoritos, en las
            mismas carpetas que en los demás.
          </p>

          {plan && (conflicts || plan.plans.some((p) => p.conflicts > 0)) && (
            <label className="archive-check">
              <input
                type="checkbox"
                checked={conflicts}
                disabled={!!taskId}
                onChange={(e) => change(() => setConflicts(e.target.checked))}
              />
              Copiar también los archivos cuyo nombre ya tiene allí un archivo distinto, como «nombre (2)». Suele ser la
              misma foto editada o girada: míralos antes en «Comparar discos».
            </label>
          )}
          {planError && <p className="dialog-warn-text">{planError}</p>}
          {planning && <p className="archive-muted">Comparando cada disco con los demás… (unos segundos por pareja)</p>}
          {plan && Object.keys(plan.changes || {}).length > 0 && (
            <div className="dialog-plan">
              <div className="dialog-plan-head"><strong>Primero, tus decisiones</strong> (fotos minimizadas y descartadas):</div>
              <ul>
                {Object.entries(plan.changes).map(([name, c]) => (
                  <li key={name}>
                    {name}: {[
                      c.reduce ? `${c.reduce.toLocaleString()} se sustituyen por su versión más pequeña (ahorra ${formatFileSize(c.saves) || '0 B'})` : null,
                      c.trash ? `${c.trash.toLocaleString()} se mueven a _papelera` : null,
                    ].filter(Boolean).join(', ')}
                  </li>
                ))}
              </ul>
              <p className="archive-muted">
                Se hace en todos los discos que participan, también donde la carpeta ya está completa. Los originales van a
                _originales_reemplazados; no se borra nada. Las cifras de abajo están calculadas antes de este paso.
              </p>
            </div>
          )}
          {plan && plan.plans.map((p) => <PlanSummary key={p.target} plan={p} />)}

          {taskId && (
            <div className="dialog-progress">
              <div className="review-progress"><span style={{ width: `${progress}%` }} /></div>
              <span className="archive-muted">
                {status === 'completed' ? 'Terminado' : status === 'failed' ? 'Ha fallado' : status === 'cancelled' ? 'Cancelado' : `Copiando… ${progress}%`}
              </span>
            </div>
          )}
          {(error || startError) && <p className="dialog-warn-text">{error || startError}</p>}
          {result?.applied && (result.applied.replaced > 0 || result.applied.trashed > 0) && (
            <div className="dialog-result">
              Tus decisiones: {result.applied.replaced.toLocaleString()} sustituidos por su versión más pequeña,{' '}
              {result.applied.trashed.toLocaleString()} movidos a _papelera
              {result.applied.error_count > 0 && <span className="dialog-warn-text"> ({result.applied.error_count} han fallado)</span>}
            </div>
          )}
          {result && <CopyOutcome result={result} again="vuelve a sincronizar" />}
        </div>

        <div className="dialog-foot">
          {!taskId && disconnected.length > 0 && (
            <span className="dialog-warn-text">Conecta {disconnected.join(' y ')}, o ponlo en «No participa»</span>
          )}
          {!taskId && disconnected.length === 0 && !ready && (
            <span className="dialog-warn-text">Hacen falta al menos dos discos, y uno que reciba</span>
          )}
          {!taskId && tooBig.length > 0 && (
            <span className="dialog-warn-text">No cabe en {tooBig.join(' ni en ')}</span>
          )}
          {isRunning ? (
            <button type="button" className="btn btn-secondary" onClick={() => catalogAPI.cancelTask(taskId)}>
              Parar tras el archivo actual
            </button>
          ) : finished ? (
            <button type="button" className="btn btn-primary" onClick={close}>Cerrar</button>
          ) : !plan ? (
            <button type="button" className="btn btn-primary" disabled={!ready || planning} onClick={workOut}>
              Ver qué le falta a cada disco
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={(files === 0 && !hasChanges) || disconnected.length > 0 || tooBig.length > 0}
              onClick={start}
            >
              {hasChanges ? 'Aplicar tus decisiones y copiar' : 'Copiar'} {files.toLocaleString()} archivos ({formatFileSize(bytes) || '0 B'})
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default CatalogSyncDialog;
