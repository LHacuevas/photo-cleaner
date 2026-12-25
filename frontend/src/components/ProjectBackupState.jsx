import { diskState, projectState } from '../utils/backupState';
import './CatalogDialogs.css';

function summaryOf({ files, none, one, unreadable, safe }) {
  if (safe) {
    return 'Todo está en 2 o más discos de backup';
  }
  if (none === files) {
    return 'No está en ningún disco de backup';
  }
  const missing = [
    none > 0 && `${none.toLocaleString()} sin copia`,
    one > 0 && `${one.toLocaleString()} en un solo disco`,
    unreadable > 0 && `${unreadable.toLocaleString()} no se pueden leer`,
  ].filter(Boolean);
  // All copied, but with another project inside its folder: that one is sent on its own
  return missing.length > 0 ? missing.join(' · ') : 'Todo en 2 o más discos, pero contiene otro proyecto';
}

// Colour of a project's card: none if it was never compared with the disks, or has changed since
export function backupClass(backup) {
  return backup && !backup.outdated && backup.coverage.files > 0
    ? `dialog-state-${projectState(backup.coverage)}` : '';
}

// On a project's card: what each backup disk had of it the last time they were compared
function ProjectBackupState({ backup }) {
  if (!backup) {
    return <div className="project-backup project-backup-when">Backups sin comprobar</div>;
  }
  const { coverage, discards, checked_at: checkedAt, outdated } = backup;
  const when = new Date(`${checkedAt}Z`).toLocaleString('es-ES', { dateStyle: 'medium', timeStyle: 'short' });
  if (outdated) {
    return (
      <div className="project-backup project-backup-when">
        El proyecto o los discos han cambiado desde la última comprobación ({when}): vuelve a comprobarlo
      </div>
    );
  }
  if (coverage.files === 0) {
    return <div className="project-backup project-backup-when">No tiene archivos que enviar ({when})</div>;
  }
  return (
    <div className="project-backup">
      <strong>{summaryOf(coverage)}</strong>
      <div className="project-backup-disks">
        {Object.entries(coverage.disks).map(([disk, present]) => {
          const [state, label] = diskState(present, coverage);
          return (
            <span key={disk} className={`project-backup-disk dialog-state-${state}`} title={label}>
              {disk}: {present.toLocaleString()} de {coverage.files.toLocaleString()}
            </span>
          );
        })}
      </div>
      {discards?.on_disks > 0 && (
        <span className="dialog-warn-text">
          {discards.on_disks.toLocaleString()} {discards.on_disks === 1 ? 'descartada sigue' : 'descartadas siguen'} en los discos
        </span>
      )}
      <span className="project-backup-when">Comprobado: {when}</span>
    </div>
  );
}

export default ProjectBackupState;
