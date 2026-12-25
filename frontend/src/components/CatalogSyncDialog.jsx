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
  [BOTH, 'Gives and receives'],
  [FAVORITES, 'Gives, receives only favorites'],
  [GIVES, 'Only gives'],
  [OUT, 'Left out'],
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
      setPlanError(apiErrorMessage(err, 'Cannot work out what each disk lacks'));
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
      setStartError(apiErrorMessage(err, 'Cannot start the sync'));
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
          <h3><RefreshCw size={18} /> Sync the backup disks</h3>
          {!isRunning && <button type="button" className="archive-chip" onClick={close} aria-label="Close"><X size={16} /></button>}
        </div>

        <div className="dialog-body">
          <p className="archive-muted">
            Each disk that receives gets everything it lacks of the others, whole disks, into the folder that pairs
            with the one it comes from. Every photo is copied once, from the first disk that has it, and of two versions
            of a photo only the larger one. Every copy is read back and checked; nothing is overwritten or deleted.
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
                  aria-label={`What ${v.name} does`}
                >
                  {ROLES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
                {roles[v.name] !== OUT && (
                  <label className="archive-check dialog-target" title="New folders are laid out as on this disk">
                    <input
                      type="radio"
                      name="sync-reference"
                      checked={ref === v.name}
                      disabled={!!taskId}
                      onChange={() => change(() => setReference(v.name))}
                    />
                    layout reference
                  </label>
                )}
                <DiskState volume={v} />
              </div>
            ))}
          </div>
          <p className="archive-muted">
            «Only gives»: a disk that is too small or in poor health passes on what only it has, and receives nothing.
            «Receives only favorites»: a small disk gets the photos and videos marked as favorites, in the same folders
            as on the others.
          </p>

          {plan && (conflicts || plan.plans.some((p) => p.conflicts > 0)) && (
            <label className="archive-check">
              <input
                type="checkbox"
                checked={conflicts}
                disabled={!!taskId}
                onChange={(e) => change(() => setConflicts(e.target.checked))}
              />
              Also copy the files whose name is taken there by a different file, as «name (2)». Usually it is the
              same photo edited or rotated: look at them first in Compare.
            </label>
          )}
          {planError && <p className="dialog-warn-text">{planError}</p>}
          {planning && <p className="archive-muted">Comparing every disk with the others… (a few seconds per pair)</p>}
          {plan && Object.keys(plan.changes || {}).length > 0 && (
            <div className="dialog-plan">
              <div className="dialog-plan-head"><strong>First, your decisions</strong> (minimized and discarded photos):</div>
              <ul>
                {Object.entries(plan.changes).map(([name, c]) => (
                  <li key={name}>
                    {name}: {[
                      c.reduce ? `${c.reduce.toLocaleString()} replaced by their smaller version (saves ${formatFileSize(c.saves) || '0 B'})` : null,
                      c.trash ? `${c.trash.toLocaleString()} moved to _papelera` : null,
                    ].filter(Boolean).join(', ')}
                  </li>
                ))}
              </ul>
              <p className="archive-muted">
                Done on every disk taking part, also where the folder is already complete. The originals go to
                _originales_reemplazados; nothing is deleted. The counts below are worked out before this step.
              </p>
            </div>
          )}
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
          {result?.applied && (result.applied.replaced > 0 || result.applied.trashed > 0) && (
            <div className="dialog-result">
              Your decisions: {result.applied.replaced.toLocaleString()} replaced by their smaller version,{' '}
              {result.applied.trashed.toLocaleString()} moved to _papelera
              {result.applied.error_count > 0 && <span className="dialog-warn-text"> ({result.applied.error_count} failed)</span>}
            </div>
          )}
          {result && <CopyOutcome result={result} again="sync again" />}
        </div>

        <div className="dialog-foot">
          {!taskId && disconnected.length > 0 && (
            <span className="dialog-warn-text">Connect {disconnected.join(' and ')}, or leave it out</span>
          )}
          {!taskId && disconnected.length === 0 && !ready && (
            <span className="dialog-warn-text">At least two disks, and one that receives</span>
          )}
          {!taskId && tooBig.length > 0 && (
            <span className="dialog-warn-text">It does not fit on {tooBig.join(' and ')}</span>
          )}
          {isRunning ? (
            <button type="button" className="btn btn-secondary" onClick={() => catalogAPI.cancelTask(taskId)}>
              Stop after the current file
            </button>
          ) : finished ? (
            <button type="button" className="btn btn-primary" onClick={close}>Close</button>
          ) : !plan ? (
            <button type="button" className="btn btn-primary" disabled={!ready || planning} onClick={workOut}>
              See what each disk lacks
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={(files === 0 && !hasChanges) || disconnected.length > 0 || tooBig.length > 0}
              onClick={start}
            >
              {hasChanges ? 'Apply your decisions and copy' : 'Copy'} {files.toLocaleString()} files ({formatFileSize(bytes) || '0 B'})
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default CatalogSyncDialog;
