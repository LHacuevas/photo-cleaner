"""
History of catalog.py runs: every scan, comparison and coverage report is recorded with its
outcome and numbers, interrupted scans included, and shown by `estado` and the API.
"""

import pytest

import catalog as catalog_cli
from database import CatalogRun
from test_catalog import disks, empty_catalog, fill_disk  # noqa: F401  (fixtures; empty_catalog is autouse)
from utils import catalog
from utils.catalog_runs import finish_run, recent_runs, start_run


@pytest.fixture(autouse=True)
def empty_history(db):
    db.query(CatalogRun).delete()
    db.commit()


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog_cli, 'REPORTS_DIR', tmp_path / "informes")
    monkeypatch.setattr(catalog_cli, 'usb_link', lambda root: None)
    return catalog_cli.main


def test_scan_compare_and_coverage_are_recorded_newest_first(db, disks, cli, capsys):  # noqa: F811
    disk_a, disk_b = disks
    fill_disk(disk_a)
    (disk_b / "x.txt").write_text("x")

    assert cli(["escanear", str(disk_a), "--nombre", "Disco A"]) == 0
    assert cli(["escanear", str(disk_b), "--nombre", "Disco B"]) == 0
    assert cli(["comparar", "Disco A", "Disco B"]) == 1
    assert cli(["cobertura", "--todos"]) == 1
    assert cli(["estado"]) == 0  # only reads: not recorded

    runs = recent_runs(db)
    assert [run.command for run in runs] == ['cobertura', 'comparar', 'escanear', 'escanear']
    coverage_run, compare_run, scan_b, scan_a = runs

    assert scan_a.outcome == 'ok' and scan_a.volumes == ['Disco A']
    assert scan_a.target == str(disk_a.resolve())
    assert scan_a.summary['files'] == 4 and scan_a.summary['new'] == 4
    assert scan_a.finished_at >= scan_a.started_at and scan_a.seconds is not None

    assert compare_run.outcome == 'con avisos' and compare_run.volumes == ['Disco A', 'Disco B']
    assert compare_run.summary['only_b'] == 1 and compare_run.summary['identical'] is False
    assert compare_run.report.endswith('.csv')

    assert coverage_run.volumes == ['Disco A', 'Disco B']
    assert coverage_run.summary['by_count']['1'] == 5  # nothing is on both disks

    assert [run.command for run in recent_runs(db, volume='Disco B')] == ['cobertura', 'comparar', 'escanear']
    assert len(recent_runs(db, limit=2)) == 2

    out = capsys.readouterr().out
    assert "Últimas ejecuciones" in out
    assert "comparar  «Disco A» / «Disco B»" in out and "1 solo en B" in out


def test_an_interrupted_scan_is_recorded_with_what_it_had_done(db, disks, cli, monkeypatch):  # noqa: F811
    disk_a, _ = disks
    fill_disk(disk_a)
    real_record = catalog._record
    calls = []

    def record_then_stop(*args):
        calls.append(args)
        if len(calls) == 3:  # Ctrl+C after two files were catalogued
            raise KeyboardInterrupt
        return real_record(*args)

    monkeypatch.setattr(catalog, '_record', record_then_stop)
    assert cli(["escanear", str(disk_a), "--nombre", "Disco A"]) == 130

    (run,) = recent_runs(db)
    assert run.outcome == 'interrumpido' and run.volumes == ['Disco A']
    assert run.finished_at is not None
    assert run.summary['files'] == 4 and run.summary['new'] == 2


def test_a_failed_command_is_recorded_with_its_error(db, disks, cli):  # noqa: F811
    assert cli(["comparar", "No existe", "Tampoco"]) == 2
    (run,) = recent_runs(db)
    assert run.outcome == 'error' and run.volumes == ['No existe', 'Tampoco']
    assert "No hay ningún disco llamado" in run.error


def test_status_shows_copies_and_renames_from_the_web(db, cli, capsys):
    copy_id = start_run(db, 'copiar', ['Disco A', 'Disco B', 'Disco C'], 'Fotos/2024')
    finish_run(db, copy_id, 'con avisos', summary={
        'copied': 7, 'bytes': 3_500_000, 'replaced_versions': 2, 'replaced_damaged': 0, 'failed': 1, 'skipped': 0,
        'targets': {'Disco B': {'copied': 4}, 'Disco C': {'copied': 3}},
    })
    rename_id = start_run(db, 'renombrar', ['Disco B'], 'Viaje')
    finish_run(db, rename_id, 'ok', summary={'files_moved': 12, 'from': 'Viaje', 'to': 'Viajes/Roma 2024'})

    repair_id = start_run(db, 'reparar', ['Disco B', 'Disco A'], 'Fotos')
    finish_run(db, repair_id, 'ok', summary={
        'copied': 3, 'bytes': 9_000_000, 'replaced_versions': 0, 'replaced_damaged': 3, 'set_aside': 1, 'deleted': 2,
        'failed': 0, 'skipped': 0, 'targets': {'Disco B': {'copied': 3}},
    })

    assert cli(["estado"]) == 0
    out = capsys.readouterr().out
    assert "reparar   «Disco B» con copias de «Disco A» Fotos" in out
    assert "3 copiados (9.0 MB), 3 sustituyen a un dañado, 1 dañados apartados, 2 vacíos borrados" in out
    assert "«Disco A» -> «Disco B» / «Disco C» Fotos/2024" in out
    assert "7 copiados (3.5 MB): «Disco B» 4, «Disco C» 3, 2 sustituyen a una versión reducida, 1 fallidos" in out
    assert "renombrar «Disco B»  ·" in out and "Viaje -> Viajes/Roma 2024, 12 archivos" in out


def test_runs_api(client, db, disks, cli):  # noqa: F811
    disk_a, _ = disks
    fill_disk(disk_a)
    cli(["escanear", str(disk_a), "--nombre", "Disco A"])

    response = client.get("/api/catalog/runs", params={"limit": 5})
    assert response.status_code == 200
    (run,) = response.json()
    assert run["command"] == "escanear" and run["outcome"] == "ok" and run["volumes"] == ["Disco A"]
    assert run["summary"]["new"] == 4 and run["seconds"] is not None
    assert client.get("/api/catalog/runs", params={"volume": "Otro"}).json() == []
