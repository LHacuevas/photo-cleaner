#!/usr/bin/env python3
"""
Vuelve a analizar (dimensiones, EXIF, hashes perceptuales) las fotos que ya están en la
base de datos, por ejemplo cuando mejora el propio análisis.

Uso (desde backend/):
    python reanalyze.py          # todas las carpetas
    python reanalyze.py 3 7      # solo las carpetas 3 y 7
"""

import argparse
import logging

from api.similar import clear_pending_groups
from database import SessionLocal, Folder, Photo, init_db
from utils.analysis import analyze_folder

logging.basicConfig(level=logging.WARNING)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder_ids", nargs="*", type=int, help="carpetas que se vuelven a analizar (por defecto, todas)")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        query = db.query(Folder)
        if args.folder_ids:
            query = query.filter(Folder.id.in_(args.folder_ids))
        folders = query.all()

        for folder in folders:
            # analyze_folder() processes photos without a hash
            db.query(Photo).filter(
                Photo.folder_id == folder.id,
                Photo.is_deleted == False
            ).update({Photo.phash: None, Photo.dhash: None}, synchronize_session=False)
            db.commit()

            result = analyze_folder(folder.id)
            clear_pending_groups(db, folder.id)
            print(f"[{folder.id}] {folder.path}: {result['analyzed']}/{result['total']} analizadas, {result['errors']} errores")
    finally:
        db.close()

    print("Hecho. Abre otra vez «Buscar duplicados» para agrupar con los hashes nuevos.")


if __name__ == "__main__":
    main()
