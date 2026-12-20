#!/usr/bin/env python3
"""
Copia de seguridad de las carpetas indexadas, en uno de estos dos modos:

  completo  todos los originales
  ligero    favoritas en original; el resto de fotos, reducidas a --lado px por el
            lado largo (3072 por defecto), con su EXIF (fecha, cámara, GPS) y fechas

Se copia todo lo que hay en cada carpeta (también vídeos y otros archivos que la
app no indexa), menos las subcarpetas de trabajo: thumbs/, web/, preferite/ y
cancellate/. Las fotos borradas (en cancellate/) no se copian. En modo ligero solo
se reducen JPEG y PNG más grandes que --lado; el resto va en original.

En el destino nunca se borra nada, y lo que ya está al día se salta, así que se
puede relanzar para continuar o actualizar (también tras cambiar de modo o de lado).

Uso (desde backend/):
    python backup.py                              # compara completo y ligero, no copia nada
    python backup.py D:\\Backup --modo ligero --simular
    python backup.py D:\\Backup --modo ligero --lado 2560
    python backup.py D:\\Backup --modo completo --carpetas 5 6
"""

import argparse
import os
import random
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from database import Folder, Photo, SessionLocal, init_db
from utils.file_times import copy_file_times
from utils.image_processing import ImageProcessor

WORKING_SUBFOLDERS = {'thumbs', 'web', 'cancellate', 'preferite'}
# Formats reduced in light mode; anything else (GIF animations, RAW, HEIC...) goes as original
REDUCIBLE_EXTENSIONS = {'.jpg', '.jpeg', '.png'}

DEFAULT_SIDE = 3072
DEFAULT_QUALITY = 3          # FFmpeg qscale: 2 = best, 3 = high, 5 = medium
COMPARE_SIDES = (2048, 2560, 3072)
SAMPLE_PHOTOS = 24           # photos reduced per folder to estimate the light mode's size
WORKERS = max(2, (os.cpu_count() or 4) // 2)

# Kinds of file in a plan
ORIGINAL = 'original'        # indexed photo copied as is (complete mode, favorite, small or not reducible)
REDUCED = 'reducida'         # indexed photo reduced to the plan's long side
OTHER = 'otro'               # not indexed by the app (videos, .aae...)


@dataclass
class Item:
    source: Path
    target: Path
    kind: str
    size: int
    long_side: int = 0       # REDUCED: long side of the copy


@dataclass
class FolderPlan:
    folder: Folder
    items: list[Item] = field(default_factory=list)
    missing: bool = False

    def count(self, *kinds) -> int:
        return sum(1 for item in self.items if item.kind in kinds)

    def size(self, *kinds) -> int:
        return sum(item.size for item in self.items if not kinds or item.kind in kinds)


def _walk_files(root: Path, skip_dirs: set[str]):
    """Files under root, skipping working subfolders (any depth) and other indexed folders"""
    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = [
            d for d in subdirectories
            if d.lower() not in WORKING_SUBFOLDERS
            and os.path.normcase(os.path.join(directory, d)) not in skip_dirs
        ]
        for name in files:
            yield Path(directory) / name


def _target_names(folders: list[Folder]) -> dict[int, str]:
    """Name of each folder inside the destination (its own name; id added if two collide)"""
    names = [Path(folder.path).name or f"carpeta_{folder.id}" for folder in folders]
    lowered = [name.lower() for name in names]
    return {
        folder.id: f"{name}_{folder.id}" if lowered.count(name.lower()) > 1 else name
        for folder, name in zip(folders, names)
    }


def _reducible(photo: Photo, file: Path, long_side: int) -> bool:
    return (
        file.suffix.lower() in REDUCIBLE_EXTENSIONS
        and bool(photo.width and photo.height)
        and max(photo.width, photo.height) > long_side
    )


def plan_folder(db, folder: Folder, mode: str, destination: Path, target_name: str,
                skip_dirs: set[str], long_side: int) -> FolderPlan:
    plan = FolderPlan(folder)
    root = Path(folder.path)
    if not root.is_dir():
        plan.missing = True
        return plan

    photos = {
        os.path.normcase(photo.filename): photo
        for photo in db.query(Photo).filter(Photo.folder_id == folder.id, Photo.is_deleted == False)
    }

    for file in _walk_files(root, skip_dirs):
        relative = file.relative_to(root)
        photo = photos.get(os.path.normcase(relative.as_posix()))
        item = Item(file, destination / target_name / relative, OTHER, file.stat().st_size)
        if photo is not None:
            item.kind = ORIGINAL
            if mode == 'ligero' and not photo.is_favorite and _reducible(photo, file, long_side):
                item.kind, item.long_side = REDUCED, long_side
        plan.items.append(item)
    return plan


def make_plans(db, mode: str, destination: Path, folder_ids: list[int], long_side: int = DEFAULT_SIDE) -> list[FolderPlan]:
    all_folders = db.query(Folder).order_by(Folder.path).all()
    folders = [f for f in all_folders if not folder_ids or f.id in folder_ids]
    names = _target_names(all_folders)
    plans = []
    for folder in folders:
        own = os.path.normcase(folder.path)
        # Indexed folders nested inside this one get their own copy
        skip = {os.path.normcase(f.path) for f in all_folders if os.path.normcase(f.path) != own}
        plans.append(plan_folder(db, folder, mode, destination, names[folder.id], skip, long_side))
    return plans


def estimate_ratio(items: list[Item], quality: int) -> float:
    """Size of the reduced copies relative to the originals, measured on a sample"""
    reduced = [item for item in items if item.kind == REDUCED]
    if not reduced:
        return 1.0
    sample = random.Random(0).sample(reduced, min(SAMPLE_PHOTOS, len(reduced)))
    with tempfile.TemporaryDirectory() as tmp:
        def reduce(index_item):
            index, item = index_item
            out = Path(tmp) / f"{index}{item.source.suffix.lower()}"
            ok = ImageProcessor.generate_resized(item.source, out, item.long_side, quality)
            return min(out.stat().st_size, item.size) if ok else item.size

        with ThreadPoolExecutor(WORKERS) as pool:
            reduced_size = sum(pool.map(reduce, enumerate(sample)))
    return reduced_size / sum(item.size for item in sample)


def estimated_size(items: list[Item], ratio: float) -> int:
    return sum(int(item.size * ratio) if item.kind == REDUCED else item.size for item in items)


def gb(size: int) -> str:
    return f"{size / 1e9:.2f} GB"


def _long_side_of(path: Path) -> int:
    try:
        with Image.open(path) as img:
            return max(img.size)
    except OSError:
        return 0


def is_up_to_date(item: Item) -> bool:
    try:
        target = item.target.stat()
    except FileNotFoundError:
        return False
    source = item.source.stat()
    if abs(target.st_mtime - source.st_mtime) >= 2:
        return False
    if target.st_size == source.st_size:
        return True  # an identical copy (for REDUCED: the original was smaller than its reduction)
    return item.kind == REDUCED and _long_side_of(item.target) == item.long_side


def copy_item(item: Item, quality: int):
    item.target.parent.mkdir(parents=True, exist_ok=True)
    if item.kind == REDUCED:
        if not ImageProcessor.generate_resized(item.source, item.target, item.long_side, quality):
            raise OSError("no se pudo reducir")
        if item.target.stat().st_size < item.size:
            return
        # Rare: the reduction came out bigger than the original, so keep the original

    partial = item.target.with_name(item.target.name + '.partial')
    shutil.copyfile(item.source, partial)
    os.replace(partial, item.target)
    copy_file_times(item.source, item.target)


def compare(db, folder_ids: list[int], sides: tuple[int, ...], quality: int):
    """Print the size of the complete mode and the estimated size of the light one, without copying"""
    dummy = Path('.')
    complete = make_plans(db, 'completo', dummy, folder_ids)
    light = {side: make_plans(db, 'ligero', dummy, folder_ids, side) for side in sides}

    print("Comparación de los modos (no se copia nada; el ligero se estima reduciendo"
          f" {SAMPLE_PHOTOS} fotos de cada carpeta)\n")
    totals = {side: 0 for side in sides}
    for index, full in enumerate(complete):
        print(f"[{full.folder.id}] {full.folder.path}")
        if full.missing:
            print("    ¡La carpeta no existe en el disco! No hay nada que copiar.\n")
            continue
        print(f"    {full.count(ORIGINAL)} fotos y {full.count(OTHER)} archivos más"
              f" ({gb(full.size(OTHER))}: vídeos, etc.)")
        print(f"    completo:        {gb(full.size()):>10}")
        for side in sides:
            plan = light[side][index]
            size = estimated_size(plan.items, estimate_ratio(plan.items, quality))
            totals[side] += size
            print(f"    ligero {side} px: {gb(size):>10}   ({plan.count(REDUCED)} fotos reducidas)")
        print()

    print(f"TOTAL completo:        {gb(sum(p.size() for p in complete)):>10}")
    for side in sides:
        print(f"TOTAL ligero {side} px: {gb(totals[side]):>10}")

    kept = sum(plan.count(ORIGINAL) for plan in light[sides[-1]])
    print(f"\nEn modo ligero a {sides[-1]} px van en original {kept} fotos: favoritas,"
          " las que ya son pequeñas y formatos que no se reducen.")


def run_backup(db, destination: Path, mode: str, folder_ids: list[int], simulate: bool,
               long_side: int, quality: int) -> int:
    for folder in db.query(Folder):
        if destination.is_relative_to(Path(folder.path).resolve()):
            print(f"El destino no puede estar dentro de una carpeta indexada: {folder.path}")
            return 1

    plans = make_plans(db, mode, destination, folder_ids, long_side)
    for plan in plans:
        if plan.missing:
            print(f"Aviso: [{plan.folder.id}] {plan.folder.path} no existe en el disco; se omite.")

    pending, to_copy = [], 0
    for plan in plans:
        folder_pending = [item for item in plan.items if not is_up_to_date(item)]
        pending += folder_pending
        to_copy += estimated_size(folder_pending, estimate_ratio(folder_pending, quality))
    items = [item for plan in plans for item in plan.items]

    detail = f", {long_side} px" if mode == 'ligero' else ""
    print(f"Modo {mode}{detail} -> {destination}")
    print(f"{len(items)} archivos ({sum(1 for i in items if i.kind == REDUCED)} fotos reducidas);"
          f" ya al día: {len(items) - len(pending)}; por copiar: {len(pending)} (~{gb(to_copy)})")

    if simulate:
        print("Simulación: no se ha copiado nada.")
        return 0
    if not pending:
        print("Todo está al día.")
        return 0

    destination.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(destination).free
    if free < to_copy * 1.05:
        print(f"No hay espacio suficiente en el destino: libres {gb(free)}, hacen falta ~{gb(to_copy)}.")
        return 1

    errors = []
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = {pool.submit(copy_item, item, quality): item for item in pending}
        for done, future in enumerate(as_completed(futures), 1):
            try:
                future.result()
            except OSError as e:
                errors.append((futures[future].source, e))
            if done % 200 == 0 or done == len(pending):
                print(f"  {done}/{len(pending)} copiados")

    if errors:
        print(f"\n{len(errors)} archivos no se pudieron copiar:")
        for source, error in errors[:20]:
            print(f"  {source}: {error}")
        return 1
    print("Copia terminada sin errores.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("destino", nargs="?", type=Path, help="carpeta del backup (sin ella: comparar los modos)")
    parser.add_argument("--modo", choices=["completo", "ligero"], help="obligatorio si hay destino")
    parser.add_argument("--lado", type=int, help=f"modo ligero: lado largo en px (por defecto {DEFAULT_SIDE})")
    parser.add_argument("--calidad", type=int, default=DEFAULT_QUALITY, choices=range(2, 11), metavar="2-10",
                        help="modo ligero: 2 = máxima, 3 = alta (por defecto), 5 = media")
    parser.add_argument("--simular", action="store_true", help="decir qué se copiaría, sin copiar")
    parser.add_argument("--carpetas", nargs="*", type=int, default=[], help="ids de carpeta (por defecto, todas)")
    args = parser.parse_args(argv)

    if args.destino and not args.modo:
        parser.error("indica --modo completo o --modo ligero")
    if args.lado is not None and args.lado < 300:
        parser.error("--lado debe ser de al menos 300 px")

    init_db()
    db = SessionLocal()
    try:
        if not args.destino:
            compare(db, args.carpetas, (args.lado,) if args.lado else COMPARE_SIDES, args.calidad)
            return 0
        return run_backup(db, args.destino.resolve(), args.modo, args.carpetas, args.simular,
                          args.lado or DEFAULT_SIDE, args.calidad)
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
