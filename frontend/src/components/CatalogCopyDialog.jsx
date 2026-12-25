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
    <span className="dialog-ok"><CheckCircle2 size={14} /> connected ({volume.root})</span>
  ) : (
    <span className="dialog-warn"><AlertTriangle size={14} /> not connected</span>
  );
}

// A sync plan also says where the files come from (`from`) and the free space of the target (`free`)
export function PlanSummary({ plan }) {
  const [showFiles, setShowFiles] = useState(false);
  const skipped = Object.entries(plan.skipped);
  return (
    <div className="dialog-plan">
      <div className="dialog-plan-head">
        <strong>{plan.target}</strong>{plan.favorites_only && ' (only favorites)'}: {plan.files.toLocaleString()} files,
        {' '}{formatFileSize(plan.bytes) || '0 B'}
        {plan.free != null && (
          <span className={fitsOn(plan) ? 'archive-muted' : 'dialog-warn-text'}>
            {' '}· {formatFileSize(plan.free) || '0 B'} free{!fitsOn(plan) && ': it does not fit'}
          </span>
        )}
      </div>
      {plan.files === 0 && <p className="archive-muted">Nothing to copy: it already has everything that can be copied.</p>}
      {!fitsOn(plan) && (
        <p className="dialog-warn-text">
          Set it to «Only gives» (it still passes on what only it has){!plan.favorites_only && ' or «receives only favorites»'},
          {' '}or make room on it first.
        </p>
      )}
      <ul>
        {plan.from?.length > 1 && (
          <li>
            From {plan.from.map((f) => `${f.source}: ${f.files.toLocaleString()} (${formatFileSize(f.bytes) || '0 B'})`).join(', ')}
          </li>
        )}
        {plan.from?.length === 1 && <li>All from {plan.from[0].source}</li>}
        {plan.copies > 0 && <li>{plan.copies.toLocaleString()} copied into the folder where the rest of their folder already is</li>}
        {plan.replace_versions > 0 && (
          <li>
            {plan.replace_versions.toLocaleString()} originals replace a smaller (recompressed) version, which is
            moved to <code>_versiones_reducidas</code> on that disk (not deleted)
          </li>
        )}
        {plan.replace_damaged > 0 && (
          <li>
            {plan.replace_damaged.toLocaleString()} replace an empty or damaged file, which is moved
            to <code>_dañados</code> (not deleted)
          </li>
        )}
        {plan.renamed > 0 && (
          <li className="dialog-warn-text">
            {plan.renamed.toLocaleString()} get «(2)» in their name: a different file with their name is already
            there. Look at them in the comparison afterwards.
          </li>
        )}
        {plan.new_folders.length > 0 && (
          <li>
            New folders: {plan.new_folders.slice(0, 8).join(', ')}
            {plan.new_folders.length > 8 && ` and ${plan.new_folders.length - 8} more`}
          </li>
        )}
        {skipped.map(([reason, count]) => (
          <li key={reason} className="archive-muted">Not copied: {count.toLocaleString()} — {reason}</li>
        ))}
      </ul>
      {plan.actions.length > 0 && (
        <button type="button" className="archive-chip" onClick={() => setShowFiles((v) => !v)}>
          {showFiles ? 'Hide the files' : 'See where each file goes'}
        </button>
      )}
      {showFiles && (
        <div className="dialog-actions-list">
          {plan.actions.slice(0, ACTIONS_SHOWN).map((action) => (
            <div key={`${action.source ?? ''}:${action.source_path}`} title={action.note}>
              <span className="archive-muted">{action.source ? `${action.source}: ` : ''}{action.source_path}</span>
              {' → '}
              {action.target_path}
              {action.aside_to && <span className="dialog-warn-text"> (the one there → {action.aside_to})</span>}
            </div>
          ))}
          {plan.files > ACTIONS_SHOWN && <div className="archive-muted">… and {plan.files - ACTIONS_SHOWN} more</div>}
        </div>
      )}
    </div>
  );
}

export function CopyOutcome({ result, again = 'copy again' }) {
  return (
    <div className="dialog-result">
      {Object.entries(result.targets).map(([name, r]) => (
        <div key={name}>
          <CheckCircle2 size={14} className="dialog-ok" /> {name}: {r.copied.toLocaleString()} copied and
          verified ({formatFileSize(r.bytes) || '0 B'})
          {r.replaced_versions > 0 && `, ${r.replaced_versions} originals in place of smaller versions`}
          {r.replaced_damaged > 0 && `, ${r.replaced_damaged} in place of damaged files`}
        </div>
      ))}
      {result.cancelled && <div className="dialog-warn-text">Stopped: what was copied is recorded; {again} to finish.</div>}
      {result.error_count > 0 && (
        <details>
          <summary className="dialog-warn-text">{result.error_count} files could not be copied</summary>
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
      .catch((err) => !cancelled && setPlanError(apiErrorMessage(err, 'Cannot work out what to copy')));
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
      setStartError(apiErrorMessage(err, 'Cannot start the copy'));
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
          <h3><CopyIcon size={18} /> Copy {kind ? `the ${kindLabel} of ` : ''}«{folderName}» from {source}</h3>
          {!isRunning && <button type="button" className="archive-chip" onClick={close} aria-label="Close"><X size={16} /></button>}
        </div>

        <div className="dialog-body">
          <p className="archive-muted">
            What these disks lack of this folder (and its subfolders) is copied from {source}. Every copy is read
            back and checked before it gets its name; nothing on the disks is overwritten or deleted.
            {kind && <strong> Only the {kindLabel}, as filtered in the comparison: the rest of the folder is left for later.</strong>}
          </p>

          <div className="dialog-disks">
            <div><span className="archive-muted">From</span> <strong>{source}</strong> <DiskState volume={byName[source]} /></div>
            <div>
              <span className="archive-muted">To</span>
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
              Also copy the files whose name is taken there by a different file, as «name (2)». Usually it is the
              same photo edited or rotated: look at them first with Files.
            </label>
          )}
          {planError && <p className="dialog-warn-text">{planError}</p>}
          {!plan && !planError && targets.length > 0 && <p className="archive-muted">Working out what to copy…</p>}
          {plan && plan.plans.map((p) => <PlanSummary key={p.target} plan={p} />)}

          {taskId && (
            <div className="dialog-progress">
              <div className="review-progress"><span style={{ width: `${progress}%` }} /></div>
              <span className="archive-muted">
                {status === 'completed' ? 'Done' : status === 'failed' ? 'Failed' : status === 'cancelled' ? 'Cancelled' : `Copying… ${progress}%`}
              </span>
            </div>
          )}
          {(error || startError) && <p className="dialog-warn-text">{error || startError}</p>}
          {result && <CopyOutcome result={result} />}
        </div>

        <div className="dialog-foot">
          {disconnected.length > 0 && !taskId && (
            <span className="dialog-warn-text">Connect {disconnected.join(' and ')} to copy</span>
          )}
          {isRunning ? (
            <button type="button" className="btn btn-secondary" onClick={() => catalogAPI.cancelTask(taskId)}>
              Stop after the current file
            </button>
          ) : finished ? (
            <button type="button" className="btn btn-primary" onClick={close}>Close</button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!plan || files === 0 || disconnected.length > 0 || !targets.length}
              onClick={start}
            >
              Copy {files.toLocaleString()} files ({formatFileSize(bytes) || '0 B'})
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default CatalogCopyDialog;
