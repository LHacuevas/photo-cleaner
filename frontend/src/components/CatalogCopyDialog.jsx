import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, Copy as CopyIcon, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import './CatalogDialogs.css';

const ACTIONS_SHOWN = 200;

const FREE_SPACE_MARGIN = 1024 ** 3;   // the backend leaves 1 GB free on the target

export function fitsOn(plan) {
  return plan.free == null || plan.bytes + FREE_SPACE_MARGIN <= plan.free;
}

export function DiskState({ volume }) {
  return volume?.connected ? (
    <span className="dialog-ok"><CheckCircle2 size={14} /> conectado ({volume.root})</span>
  ) : (
    <span className="dialog-warn"><AlertTriangle size={14} /> sin conectar</span>
  );
}

// A sync plan also says where the files come from (`from`) and the free space of the target (`free`)
export function PlanSummary({ plan }) {
  const [showFiles, setShowFiles] = useState(false);
  const skipped = Object.entries(plan.skipped);
  return (
    <div className="dialog-plan">
      <div className="dialog-plan-head">
        <strong>{plan.target}</strong>{plan.favorites_only && ' (solo favoritas)'}: {plan.files.toLocaleString()} archivos,
        {' '}{formatFileSize(plan.bytes) || '0 B'}
        {plan.free != null && (
          <span className={fitsOn(plan) ? 'archive-muted' : 'dialog-warn-text'}>
            {' '}· {formatFileSize(plan.free) || '0 B'} libres{!fitsOn(plan) && ': no cabe'}
          </span>
        )}
      </div>
      {plan.files === 0 && <p className="archive-muted">Nada que copiar: ya tiene todo lo que se puede copiar.</p>}
      {!fitsOn(plan) && (
        <p className="dialog-warn-text">
          Ponlo en «Solo da» (sigue dando lo que solo tiene él){!plan.favorites_only && ' o en «Da, y recibe solo favoritas»'},
          {' '}o haz sitio antes.
        </p>
      )}
      <ul>
        {plan.from?.length > 1 && (
          <li>
            Desde {plan.from.map((f) => `${f.source}: ${f.files.toLocaleString()} (${formatFileSize(f.bytes) || '0 B'})`).join(', ')}
          </li>
        )}
        {plan.from?.length === 1 && <li>Todo desde {plan.from[0].source}</li>}
        {plan.copies > 0 && <li>{plan.copies.toLocaleString()} se copian en la carpeta donde ya está el resto de su carpeta</li>}
        {plan.replace_versions > 0 && (
          <li>
            {plan.replace_versions.toLocaleString()} originales sustituyen a una versión más pequeña (recomprimida), que se
            mueve a <code>_versiones_reducidas</code> en ese disco (no se borra)
          </li>
        )}
        {plan.replace_damaged > 0 && (
          <li>
            {plan.replace_damaged.toLocaleString()} sustituyen a un archivo vacío o dañado, que se mueve
            a <code>_dañados</code> (no se borra)
          </li>
        )}
        {plan.renamed > 0 && (
          <li className="dialog-warn-text">
            {plan.renamed.toLocaleString()} llevarán «(2)» en el nombre: allí ya hay un archivo distinto que se llama
            igual. Míralos después en la comparación.
          </li>
        )}
        {plan.new_folders.length > 0 && (
          <li>
            Carpetas nuevas: {plan.new_folders.slice(0, 8).join(', ')}
            {plan.new_folders.length > 8 && ` y ${plan.new_folders.length - 8} más`}
          </li>
        )}
        {skipped.map(([reason, count]) => (
          <li key={reason} className="archive-muted">No se copian: {count.toLocaleString()} — {reason}</li>
        ))}
      </ul>
      {plan.actions.length > 0 && (
        <button type="button" className="archive-chip" onClick={() => setShowFiles((v) => !v)}>
          {showFiles ? 'Ocultar los archivos' : 'Ver adónde va cada archivo'}
        </button>
      )}
      {showFiles && (
        <div className="dialog-actions-list">
          {plan.actions.slice(0, ACTIONS_SHOWN).map((action) => (
            <div key={`${action.source ?? ''}:${action.source_path}`} title={action.note}>
              <span className="archive-muted">{action.source ? `${action.source}: ` : ''}{action.source_path}</span>
              {' → '}
              {action.target_path}
              {action.aside_to && <span className="dialog-warn-text"> (el que hay allí → {action.aside_to})</span>}
            </div>
          ))}
          {plan.files > ACTIONS_SHOWN && <div className="archive-muted">… y {plan.files - ACTIONS_SHOWN} más</div>}
        </div>
      )}
    </div>
  );
}

export function CopyOutcome({ result, again = 'vuelve a copiar' }) {
  return (
    <div className="dialog-result">
      {Object.entries(result.targets).map(([name, r]) => (
        <div key={name}>
          <CheckCircle2 size={14} className="dialog-ok" /> {name}: {r.copied.toLocaleString()} copiados y
          comprobados ({formatFileSize(r.bytes) || '0 B'})
          {r.registered > 0 && `, ${r.registered.toLocaleString()} ya estaban: comprobados y anotados`}
          {r.replaced_versions > 0 && `, ${r.replaced_versions} originales en lugar de versiones más pequeñas`}
          {r.replaced_damaged > 0 && `, ${r.replaced_damaged} en lugar de archivos dañados`}
        </div>
      ))}
      {result.cancelled && <div className="dialog-warn-text">Parado: lo copiado queda anotado; {again} para terminar.</div>}
      {result.error_count > 0 && (
        <details>
          <summary className="dialog-warn-text">{result.error_count} archivos no se han podido copiar</summary>
          {result.errors.map((e) => <div key={e.path} className="archive-muted">{e.path}: {e.error}</div>)}
        </details>
      )}
    </div>
  );
}

// kind / kindLabel: only the photos, videos or other files of the folder (the filter of Compare)
function CatalogCopyDialog({ source, folder, folderName, defaultTarget, volumes, kind, kindLabel, onClose, onDone }) {
  const [targets, setTargets] = useState([defaultTarget]);
  const [conflicts, setConflicts] = useState(false);
  const [plan, setPlan] = useState(null);
  const [planError, setPlanError] = useState(null);
  const [startError, setStartError] = useState(null);
  const { setTaskId, taskId, status, progress, isRunning, error, result } = useBackgroundTask();

  const byName = Object.fromEntries(volumes.map((v) => [v.name, v]));
  const others = volumes.filter((v) => v.name !== source);

  useEffect(() => {
    if (!targets.length) {
      return undefined;
    }
    let cancelled = false;
    catalogAPI.copyPlan(source, targets, folder, conflicts, kind)
      .then((response) => !cancelled && setPlan(response.data))
      .catch((err) => !cancelled && setPlanError(apiErrorMessage(err, 'No se puede calcular qué hay que copiar')));
    return () => {
      cancelled = true;
    };
  }, [source, targets, folder, conflicts, kind]);

  const toggleTarget = (name) => {
    setPlan(null);
    setPlanError(null);
    setTargets((current) => (current.includes(name) ? current.filter((t) => t !== name) : [...current, name]));
  };

  const start = async () => {
    setStartError(null);
    try {
      const response = await catalogAPI.copyRun(source, targets, folder, conflicts, kind);
      setTaskId(response.data.task_id);
    } catch (err) {
      setStartError(apiErrorMessage(err, 'No se puede empezar la copia'));
    }
  };

  const finished = ['completed', 'failed', 'cancelled'].includes(status);
  const files = plan ? plan.plans.reduce((sum, p) => sum + p.files, 0) : 0;
  const bytes = plan ? plan.plans.reduce((sum, p) => sum + p.bytes, 0) : 0;
  const disconnected = [source, ...targets].filter((name) => !byName[name]?.connected);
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
          <h3><CopyIcon size={18} /> Copiar {kind ? `${kindLabel} de ` : ''}«{folderName}» desde {source}</h3>
          {!isRunning && <button type="button" className="archive-chip" onClick={close} aria-label="Cerrar"><X size={16} /></button>}
        </div>

        <div className="dialog-body">
          <p className="archive-muted">
            Lo que les falta a estos discos de esta carpeta (y de sus subcarpetas) se copia desde {source}. Cada copia se
            relee y se comprueba antes de recibir su nombre; en los discos no se sobrescribe ni se borra nada.
            {kind && <strong> Solo {kindLabel}, como en el filtro de la comparación: el resto de la carpeta queda para después.</strong>}
          </p>

          <div className="dialog-disks">
            <div><span className="archive-muted">Desde</span> <strong>{source}</strong> <DiskState volume={byName[source]} /></div>
            <div>
              <span className="archive-muted">A</span>
              {others.map((v) => (
                <label key={v.name} className="archive-check dialog-target">
                  <input
                    type="checkbox"
                    checked={targets.includes(v.name)}
                    disabled={!!taskId}
                    onChange={() => toggleTarget(v.name)}
                  />
                  {v.name} <DiskState volume={v} />
                </label>
              ))}
            </div>
          </div>

          {plan && (conflicts || plan.plans.some((p) => p.conflicts > 0)) && (
            <label className="archive-check">
              <input
                type="checkbox"
                checked={conflicts}
                disabled={!!taskId}
                onChange={(e) => {
                  setPlan(null);
                  setConflicts(e.target.checked);
                }}
              />
              Copiar también los archivos cuyo nombre ya tiene allí un archivo distinto, como «nombre (2)». Suele ser la
              misma foto editada o girada: míralos antes con «Archivos».
            </label>
          )}
          {planError && <p className="dialog-warn-text">{planError}</p>}
          {!plan && !planError && targets.length > 0 && <p className="archive-muted">Calculando qué hay que copiar…</p>}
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
          {result && <CopyOutcome result={result} />}
        </div>

        <div className="dialog-foot">
          {disconnected.length > 0 && !taskId && (
            <span className="dialog-warn-text">Conecta {disconnected.join(' y ')} para copiar</span>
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
              disabled={!plan || files === 0 || disconnected.length > 0 || !targets.length}
              onClick={start}
            >
              Copiar {files.toLocaleString()} archivos ({formatFileSize(bytes) || '0 B'})
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default CatalogCopyDialog;
