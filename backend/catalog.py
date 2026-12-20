#!/usr/bin/env python3
"""
Catálogo de archivo: qué fotos (y vídeos y demás archivos) hay en cada disco,
identificadas por su contenido (sha256), no por el nombre ni la carpeta.

Catalogar es SOLO LECTURA: no se escribe nada en el disco. Las miniaturas de las
fotos se guardan en la caché del PC (backend/catalog_cache, o PHOTO_CLEANER_CATALOG_CACHE).
Se puede interrumpir con Ctrl+C y relanzar: lo que ya está catalogado y no ha cambiado
no se vuelve a leer.

  escanear  cataloga un disco entero o una carpeta suya. La primera vez que se ve un
            disco hay que darle un nombre; después se reconoce por su número de serie
            aunque cambie de letra.
  comparar  compara el contenido de dos discos (o de una carpeta de cada uno): qué hay
            solo en uno, qué archivos no se pueden leer y cuáles han desaparecido.
            Deja un CSV (separado por ';', para Excel) en backend/informes/.
  estado    discos catalogados y archivos que solo están en un disco.

Uso (desde backend/):
    python catalog.py escanear E:\\ --nombre "WD 4TB azul"
    python catalog.py escanear F:\\ --nombre "Seagate 2TB"
    python catalog.py comparar "WD 4TB azul" "Seagate 2TB"
    python catalog.py comparar "WD 4TB azul" "Seagate 2TB" --en-a Fotos --en-b "Backup/Fotos"
    python catalog.py estado
    python catalog.py estado --una-copia
"""

import argparse
import csv
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from config import BACKEND_DIR
from database import SessionLocal, init_db
from utils.catalog import DEFAULT_WORKERS, ROLES, CatalogError, compare, scan, single_copy_files, status

REPORTS_DIR = BACKEND_DIR / 'informes'
KIND_NAMES = {'photo': 'fotos', 'video': 'vídeos', 'other': 'otros'}


def human_size(size: int) -> str:
    for unit, factor in (('TB', 1e12), ('GB', 1e9), ('MB', 1e6), ('KB', 1e3)):
        if size >= factor:
            return f"{size / factor:.1f} {unit}"
    return f"{size} B"


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"
    if seconds >= 60:
        return f"{seconds // 60} min"
    return f"{seconds} s"


class ProgressLine:
    def __init__(self):
        self.started = time.monotonic()

    def __call__(self, done: int, total: int, bytes_done: int, bytes_total: int):
        if done == 0:
            # Listing the disk comes first and can take minutes: it must not count in the speed
            self.started = time.monotonic()
            print(f"  {total} archivos por leer ({human_size(bytes_total)}); el resto ya estaba catalogado")
            return
        elapsed = time.monotonic() - self.started
        line = f"  {done}/{total} archivos · {human_size(bytes_done)} de {human_size(bytes_total)}"
        if elapsed > 2 and bytes_done:
            rate = bytes_done / elapsed
            line += f" · {human_size(rate)}/s · quedan ~{_duration((bytes_total - bytes_done) / rate)}"
        print(f"\r{line:<100}", end='' if done < total else '\n', flush=True)


def _safe_name(text: str) -> str:
    return re.sub(r'[^\w.-]+', '_', text).strip('_')


def cmd_scan(db, args) -> int:
    print(f"Catalogando {args.ruta} (solo lectura). Listando archivos…")
    result = scan(db, args.ruta, args.nombre, args.rol, args.hilos, ProgressLine())
    print(f"\nDisco «{result.volume}» — {result.root}")
    print(f"  {result.files} archivos: {result.unchanged} ya catalogados sin cambios, {result.new} nuevos")
    if result.moved:
        print(f"  {result.moved} reconocidos en otra carpeta (movidos) sin volver a leerlos")
    print(f"  {result.new_assets} contenidos distintos añadidos al catálogo; {human_size(result.bytes_hashed)} leídos")
    if result.changed:
        print(f"  ¡ATENCIÓN! {result.changed} archivos tienen un contenido distinto del de la última vez")
    if result.missing:
        print(f"  ¡ATENCIÓN! {result.missing} archivos catalogados antes ya no están (marcados como «falta»)")
    if result.errors:
        print(f"  ¡ATENCIÓN! {result.errors} archivos no se han podido leer: el disco puede estar fallando")
    if result.damaged_images:
        print(f"  {result.damaged_images} fotos se leen pero no se abren como imagen (dañadas o formato raro)")
    for problem in result.unreadable_dirs[:20]:
        print(f"  No se puede leer: {problem}")
    if len(result.unreadable_dirs) > 20:
        print(f"  … y {len(result.unreadable_dirs) - 20} carpetas o archivos más que no se pueden leer")
    return 1 if result.errors or result.unreadable_dirs else 0


def _write_compare_csv(result, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f, delimiter=';')
        writer.writerow(['situación', 'disco', 'ruta', 'tipo', 'tamaño (bytes)', 'fecha de la foto', 'nota'])
        for row in result.rows:
            situation = row.situation.replace('_A', f' {result.name_a}').replace('_B', f' {result.name_b}')
            writer.writerow([
                situation.replace('_', ' '), row.volume, row.rel_path, KIND_NAMES.get(row.kind, row.kind or ''),
                row.size if row.size is not None else '',
                row.date_taken.strftime('%Y-%m-%d %H:%M:%S') if row.date_taken else '', row.note,
            ])


def cmd_compare(db, args) -> int:
    result = compare(db, args.disco_a, args.disco_b, args.en_a or '', args.en_b or '')
    a, b = result.name_a, result.name_b
    print(f"A = «{a}»{' / ' + args.en_a if args.en_a else ''}: {result.files_a} archivos, {human_size(result.bytes_a)}")
    print(f"B = «{b}»{' / ' + args.en_b if args.en_b else ''}: {result.files_b} archivos, {human_size(result.bytes_b)}")
    print(f"  Contenidos en los dos discos: {result.common}")
    print(f"  Solo en A: {result.only_a}")
    print(f"  Solo en B: {result.only_b}")
    if result.duplicates_a or result.duplicates_b:
        print(f"  Copias repetidas dentro del mismo disco: {result.duplicates_a} en A, {result.duplicates_b} en B")
    if result.unreadable:
        print(f"  ¡ATENCIÓN! Archivos que no se pudieron leer: {result.unreadable}")
    if result.damaged_images:
        print(f"  Fotos que no se abren como imagen: {result.damaged_images}")
    if result.missing:
        print(f"  Archivos que ya no estaban en el último escaneo: {result.missing} (vuelve a escanear si es antiguo)")

    if result.identical:
        print("\nLos dos tienen exactamente el mismo contenido.")
        return 0

    report = args.informe or REPORTS_DIR / (
        f"comparacion_{_safe_name(a)}_vs_{_safe_name(b)}_{datetime.now():%Y%m%d-%H%M}.csv")
    _write_compare_csv(result, report)
    print(f"\nDetalle ({len(result.rows)} filas): {report}")
    return 1


def cmd_status(db, args) -> int:
    report = status(db)
    if not report.volumes:
        print("Todavía no hay ningún disco catalogado. Empieza con: python catalog.py escanear E:\\ --nombre \"...\"")
        return 0

    print("Discos:")
    for v in report.volumes:
        scanned = v.last_scanned.strftime('%Y-%m-%d %H:%M') if v.last_scanned else 'nunca'
        print(f"  {v.name:<24} {v.role:<8} {v.files:>8} archivos {human_size(v.bytes):>10}   "
              f"escaneado: {scanned} (UTC)   serie {v.serial}{', etiqueta ' + v.label if v.label else ''}")
        if v.errors or v.missing:
            print(f"  {'':<24} ¡ATENCIÓN! {v.errors} ilegibles, {v.missing} desaparecidos")

    print("\nContenidos distintos en el catálogo:")
    for kind, count in sorted(report.assets_by_kind.items()):
        single = report.single_volume.get(kind, 0)
        none = report.no_copy.get(kind, 0)
        line = f"  {KIND_NAMES.get(kind, kind):<8} {count:>8}   en un solo disco: {single}"
        if none:
            line += f"   ¡sin ninguna copia legible!: {none}"
        print(line)

    if args.una_copia is not None:
        rows = single_copy_files(db, None if args.todos else 'photo')
        path = args.una_copia or REPORTS_DIR / f"una_sola_copia_{datetime.now():%Y%m%d-%H%M}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f, delimiter=';')
            writer.writerow(['disco', 'ruta'])
            writer.writerows(rows)
        print(f"\n{len(rows)} archivos en un solo disco: {path}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='orden', required=True)

    p = commands.add_parser('escanear', help='catalogar un disco o una carpeta (solo lectura)')
    p.add_argument('ruta', type=Path)
    p.add_argument('--nombre', help='nombre del disco (obligatorio la primera vez)')
    p.add_argument('--rol', choices=ROLES, help='archivo (por defecto), backup o trabajo')
    p.add_argument('--hilos', type=int, default=DEFAULT_WORKERS,
                   help=f'archivos a la vez (por defecto {DEFAULT_WORKERS}; en un disco duro lento, prueba con 2-4)')

    p = commands.add_parser('comparar', help='comparar el contenido de dos discos')
    p.add_argument('disco_a')
    p.add_argument('disco_b')
    p.add_argument('--en-a', help='comparar solo esta carpeta del disco A (ruta desde la raíz)')
    p.add_argument('--en-b', help='comparar solo esta carpeta del disco B (ruta desde la raíz)')
    p.add_argument('--informe', type=Path, help='dónde guardar el CSV')

    p = commands.add_parser('estado', help='discos catalogados y archivos con una sola copia')
    p.add_argument('--una-copia', nargs='?', const='', type=lambda s: Path(s) if s else '',
                   help='guardar en un CSV las fotos que están en un solo disco')
    p.add_argument('--todos', action='store_true', help='con --una-copia: también vídeos y otros archivos')

    args = parser.parse_args(argv)
    for attr in ('en_a', 'en_b'):
        if getattr(args, attr, None):
            setattr(args, attr, args.__dict__[attr].replace('\\', '/').strip('/'))

    init_db()
    db = SessionLocal()
    try:
        handler = {'escanear': cmd_scan, 'comparar': cmd_compare, 'estado': cmd_status}[args.orden]
        return handler(db, args)
    except CatalogError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrumpido. Lo catalogado hasta ahora está guardado: relanza la misma orden para continuar.")
        return 130
    finally:
        db.close()


if __name__ == '__main__':
    sys.exit(main())
