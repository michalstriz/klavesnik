"""Aplikuje připravenou aktualizaci (_update/new) a při chybě vrátí původní soubory.

Spouští ho start.bat poté, co GUI skončí s kódem 42. Používá jen standardní knihovnu.
"""
import json
import os
import re
import shutil
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
UPDATE_DIR = APP_DIR / "_update"
STAGE_DIR = UPDATE_DIR / "new"
BACKUP_DIR = UPDATE_DIR / "backup"
ZIP_PATH = UPDATE_DIR / "update.zip"
PENDING = UPDATE_DIR / "pending.json"
RESULT = UPDATE_DIR / "result.json"

PY_NAME = re.compile(r"[A-Za-z0-9_]+\.py")  # smazat se smí jen takové .py přímo v kořeni aplikace


def _version():
    try:
        return json.loads(PENDING.read_text(encoding="utf-8")).get("version", "")
    except (OSError, ValueError, AttributeError):
        return ""


def _write_result(ok, version, error=""):
    try:
        RESULT.write_text(json.dumps({"ok": ok, "version": version, "error": error},
                                     ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _cleanup():
    shutil.rmtree(STAGE_DIR, ignore_errors=True)
    for p in (ZIP_PATH, PENDING):
        try:
            p.unlink()
        except OSError:
            pass


def apply():
    """True = aktualizováno, False = selhalo a vráceno zpět, None = nebylo co aplikovat."""
    files = sorted(p for p in STAGE_DIR.iterdir() if p.is_file()) if STAGE_DIR.is_dir() else []
    if not files:
        return None
    version = _version()
    new_names = {p.name for p in files}
    # staré .py, které v nové verzi nejsou (např. přejmenované), se smažou
    stale = sorted(p for p in APP_DIR.iterdir()
                   if p.is_file() and PY_NAME.fullmatch(p.name) and p.name not in new_names)
    shutil.rmtree(BACKUP_DIR, ignore_errors=True)
    BACKUP_DIR.mkdir(parents=True)
    touched = []  # (název, existoval už)
    removed = []
    try:
        for src in files:
            dst = APP_DIR / src.name
            existed = dst.exists()
            if existed:
                shutil.copy2(dst, BACKUP_DIR / src.name)
            touched.append((src.name, existed))
            tmp = dst.with_name(dst.name + ".new")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
        for old in stale:
            shutil.copy2(old, BACKUP_DIR / old.name)
            removed.append(old.name)
            old.unlink()
    except Exception as e:
        for name, existed in touched:
            dst = APP_DIR / name
            try:
                dst.with_name(name + ".new").unlink()
            except OSError:
                pass
            try:
                if existed:
                    shutil.copy2(BACKUP_DIR / name, dst)
                else:
                    dst.unlink()
            except OSError:
                pass
        for name in removed:
            try:
                shutil.copy2(BACKUP_DIR / name, APP_DIR / name)
            except OSError:
                pass
        _write_result(False, version, str(e))
        _cleanup()
        return False
    _cleanup()
    _write_result(True, version)
    return True


if __name__ == "__main__":
    res = apply()
    if res is True:
        print("Aktualizace dokoncena.")
    elif res is False:
        print("Aktualizace selhala, vracena puvodni verze.")
    sys.exit(1 if res is False else 0)
