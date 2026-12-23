import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, Wrench, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import './CatalogDialogs.css';

const LISTED = 100;
const SITUATION = { empty: 'empty (0 bytes)', damaged: 'does not open', unreadable: 'unreadable' };

function DiskState({ volume }) {
  return volume?.connected ? (
    <span className="dialog-ok"><CheckCircle2 size={14} /> connected ({volume.root})</span>
  ) : (
    <span className="dialog-warn"><AlertTriangle size={14} /> not connected</span>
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
      .catch((err) => !cancelled && setPlanError(apiErrorMessage(err, 'Cannot work out the repair')));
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
      setStartError(apiErrorMessage(err, 'Cannot start the repair'));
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
          <h3><Wrench size={18} /> Repair {kind ? `the ${kindLabel} of ` : ''}«{folderName}» on {disk}</h3>
          {!isRunning && <button type="button" className="archive-chip" onClick={close} aria-label="Close"><X size={16} /></button>}
        </div>

        <div className="dialog-body">
          <p className="archive-muted">
            The empty or damaged files of this folder (and its subfolders) are replaced by the good copy of another
            disk: the file with the same name in the folder that pairs with this one. The broken file is moved
            to <code>_dañados</code> on {disk}, never deleted.
            {kind && <strong> Only the {kindLabel}, as filtered in the comparison.</strong>}
          </p>

          <div className="dialog-disks">
            <div><span className="archive-muted">Repair</span> <strong>{disk}</strong> <DiskState volume={byName[disk]} /></div>
            <div>
              <span className="archive-muted">Good copies from</span>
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
          {!plan && !planError && <p className="archive-muted">Looking for good copies…</p>}
          {plan && (
            <div className="dialog-plan">
              <ul>
                <li>
                  <strong>{plan.repairs.toLocaleString()}</strong> replaced by the good copy from {plan.source}
                  {plan.repairs > 0 && ` (${formatFileSize(plan.bytes)})`}
                </li>
                {plan.intact_elsewhere > 0 && (
                  <li>
                    {plan.intact_elsewhere.toLocaleString()} are broken extra copies of photos {disk} already has
                    intact in another folder: they are only moved to <code>_dañados</code>
                  </li>
                )}
                <li className={plan.unrecoverable_count ? 'dialog-warn-text' : 'archive-muted'}>
                  {plan.unrecoverable_count.toLocaleString()} have no good copy on {plan.source}
                  {plan.unrecoverable_count > 0 && ': look for them on another disk, the phone or the cloud'}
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
                    Clean those up: delete the {empties.toLocaleString()} empty ones, which have nothing to lose, and
                    move the {damaged.toLocaleString()} damaged ones to <code>_dañados</code> (they may still hold
                    part of the photo). Once you have looked at <code>_dañados</code>, you can delete it yourself.
                  </span>
                </label>
              )}
              {(plan.actions.length > 0 || plan.unrecoverable.length > 0) && (
                <button type="button" className="archive-chip" onClick={() => setShowFiles((v) => !v)}>
                  {showFiles ? 'Hide the files' : 'See the files'}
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
                      {f.path} — {SITUATION[f.situation] || f.situation}, no good copy
                    </div>
                  ))}
                  {plan.unrecoverable_count > LISTED && (
                    <div className="archive-muted">… and {plan.unrecoverable_count - LISTED} more without a good copy</div>
                  )}
                </div>
              )}
            </div>
          )}

          {taskId && (
            <div className="dialog-progress">
              <div className="review-progress"><span style={{ width: `${progress}%` }} /></div>
              <span className="archive-muted">
                {status === 'completed' ? 'Done' : status === 'failed' ? 'Failed' : status === 'cancelled' ? 'Cancelled' : `Repairing… ${progress}%`}
              </span>
            </div>
          )}
          {(error || startError) && <p className="dialog-warn-text">{error || startError}</p>}
          {result && Object.entries(result.targets).map(([name, r]) => (
            <div key={name} className="dialog-result">
              <div>
                <CheckCircle2 size={14} className="dialog-ok" /> {name}: {r.replaced_damaged} repaired,
                {' '}{r.set_aside} moved to _dañados, {r.deleted} empty files deleted
              </div>
              {result.error_count > 0 && (
                <details>
                  <summary className="dialog-warn-text">{result.error_count} could not be done</summary>
                  {result.errors.map((e) => <div key={e.path} className="archive-muted">{e.path}: {e.error}</div>)}
                </details>
              )}
            </div>
          ))}
        </div>

        <div className="dialog-foot">
          {disconnected.length > 0 && !taskId && (
            <span className="dialog-warn-text">Connect {disconnected.join(' and ')}</span>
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
              disabled={!plan || work === 0 || disconnected.length > 0}
              onClick={start}
            >
              {work === 0 ? 'Nothing to repair' : `Repair ${work.toLocaleString()} files`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default CatalogRepairDialog;
