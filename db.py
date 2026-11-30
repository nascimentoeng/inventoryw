"""
db.py - Banco local JSON com escrita atomica e backup rotativo.

- save_db escreve num arquivo temporario e faz os.replace (atomico):
  um crash no meio da escrita nunca deixa o banco pela metade.
- Antes de cada escrita, copia o banco anterior para backups/ com timestamp,
  mantendo os KEEP_BACKUPS mais recentes.
"""

import json
import os
import shutil
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR)))
DB_PATH = DATA_DIR / "resultados_gaw.json"
BACKUP_DIR = DATA_DIR / "backups"
KEEP_BACKUPS = 10


def load_db(path: Path = DB_PATH):
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if not isinstance(data, list):
        return []
    for r in data:
        if isinstance(r, dict) and "uploaded_at" not in r:
            r["uploaded_at"] = "2026-01-01T00:00:00"
    return data


def save_db(records, path: Path = DB_PATH, backup_dir: Path = BACKUP_DIR):
    backup_dir.mkdir(exist_ok=True)
    if path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, backup_dir / f"resultados_gaw-{stamp}.json")
        prune_backups(backup_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def prune_backups(backup_dir: Path = BACKUP_DIR, keep: int = KEEP_BACKUPS):
    files = sorted(backup_dir.glob("resultados_gaw-*.json"))
    for old in files[:-keep] if len(files) > keep else []:
        old.unlink()
