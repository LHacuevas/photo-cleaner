// How much of a project the backup disks have, from the coverage of utils/project_backup.py.
// Green: everything; red: nothing; amber: a part. The colours are the .dialog-state-* classes of CatalogDialogs.css

export function diskState(present, coverage) {
  if (present === 0) {
    return ['none', 'Nada'];
  }
  return present === coverage.files && !coverage.unreadable ? ['complete', 'Completo'] : ['partial', 'Parcial'];
}

// The project as a whole: green only when it can leave the PC (everything on two or more disks)
export function projectState(coverage) {
  if (coverage.safe) {
    return 'complete';
  }
  return coverage.files > 0 && coverage.none === coverage.files ? 'none' : 'partial';
}
