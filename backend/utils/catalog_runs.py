"""
History of catalog runs: when each scan, comparison or coverage report of catalog.py ran, and
each copy or rename started from the web (utils/catalog_sync.py), on what, how long it took and
how it ended (with a summary of its numbers).

A run is saved when it starts and completed when it ends, so a scan stopped with Ctrl+C is
recorded as interrupted with what it had done so far. A row left "en curso" whose console
was closed never gets an end.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from database import CatalogRun, utcnow

RUNNING, OK, WARNINGS, INTERRUPTED, ERROR = 'en curso', 'ok', 'con avisos', 'interrumpido', 'error'


def start_run(db: Session, command: str, volumes: Optional[list] = None, target: Optional[str] = None) -> int:
    run = CatalogRun(command=command, started_at=utcnow(), outcome=RUNNING,
                     volumes=json.dumps(volumes or [], ensure_ascii=False), target=target)
    db.add(run)
    db.commit()
    return run.id


def finish_run(db: Session, run_id: int, outcome: str, volumes: Optional[list] = None,
               target: Optional[str] = None, summary: Optional[dict] = None,
               report: Optional[str] = None, error: Optional[str] = None):
    run = db.get(CatalogRun, run_id)
    if run is None:
        return
    run.finished_at = utcnow()
    run.outcome = outcome
    if volumes is not None:
        run.volumes = json.dumps(volumes, ensure_ascii=False)
    if target is not None:
        run.target = target
    if summary is not None:
        run.summary = json.dumps(summary, ensure_ascii=False, default=str)
    run.report = report
    run.error = error
    db.commit()


@dataclass
class RunInfo:
    id: int
    command: str
    started_at: datetime
    finished_at: Optional[datetime]
    outcome: str
    volumes: list
    target: Optional[str]
    summary: dict
    report: Optional[str]
    error: Optional[str]

    @property
    def seconds(self) -> Optional[float]:
        return (self.finished_at - self.started_at).total_seconds() if self.finished_at else None


def recent_runs(db: Session, limit: int = 20, volume: Optional[str] = None) -> list[RunInfo]:
    """Newest first; with `volume`, only the runs that involved that disk"""
    query = db.query(CatalogRun).order_by(CatalogRun.started_at.desc(), CatalogRun.id.desc())
    runs = []
    for row in query:
        volumes = json.loads(row.volumes or '[]')
        if volume and volume not in volumes:
            continue
        runs.append(RunInfo(row.id, row.command, row.started_at, row.finished_at, row.outcome, volumes,
                            row.target, json.loads(row.summary or '{}'), row.report, row.error))
        if len(runs) >= limit:
            break
    return runs


def scan_summary(result) -> dict:
    """The numbers of a ScanResult worth keeping (not its list of problem files)"""
    return {
        'files': result.files, 'unchanged': result.unchanged, 'new': result.new, 'moved': result.moved,
        'changed': result.changed, 'missing': result.missing, 'errors': result.errors, 'empty': result.empty,
        'damaged_images': result.damaged_images, 'new_assets': result.new_assets,
        'bytes_hashed': result.bytes_hashed, 'unreadable_dirs': len(result.unreadable_dirs),
    }


def compare_summary(result) -> dict:
    return {
        'files_a': result.files_a, 'files_b': result.files_b, 'common': result.common,
        'only_a': result.only_a, 'only_b': result.only_b, 'unreadable': result.unreadable,
        'empty': result.empty, 'damaged_images': result.damaged_images, 'missing': result.missing,
        'identical': result.identical,
    }


def coverage_summary(result) -> dict:
    return {
        'total': result.total, 'total_bytes': result.total_bytes,
        # JSON keys are strings: "on how many disks" -> contents
        'by_count': {str(count): contents for count, (contents, _) in result.by_count.items()},
        'missing': {name: contents for name, (contents, _) in result.missing.items()},
        'flagged': len(result.flagged_files), 'complete': result.complete, 'unfinished': list(result.unfinished),
    }
