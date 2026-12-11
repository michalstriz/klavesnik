import json
import os
import re
import shutil
import sys
import time
import unicodedata
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
UPDATE_DIR = APP_DIR / "_update"
STAGE_DIR = UPDATE_DIR / "new"
BACKUP_DIR = UPDATE_DIR / "backup"
ZIP_PATH = UPDATE_DIR / "update.zip"
PENDING = UPDATE_DIR / "pending.json"
RESULT = UPDATE_DIR / "result.json"

PY_NAME = re.compile(r"[A-Za-z0-9_]+\.py")  # smazat se smí jen takové .py přímo v kořeni aplikace


def _say(level, msg):
    try:
        s = unicodedata.normalize("NFKD", " ".join(str(msg).split()))
        s = "".join(c for c in s if not unicodedata.combining(c))
        s = s.encode("ascii", "replace").decode("ascii")
        print(f"[{time.strftime('%H:%M:%S')}] {level:<5}  [Aktualizace] {s}", flush=True)
    except Exception:
        pass


def _version():
    try:
        return json.loads(PENDING.read_text(encoding="utf-8")).get("version", "")
    except (OSError, ValueError, AttributeError):
        return ""


def _write_result(ok, version, error=""):
    try:
        RESULT.write_text(json.dumps({"ok": ok, "version": version, "error": error},
                                     ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        _say("WARN", f"Vysledek aktualizace se nepodarilo zapsat do result.json ({e}).")


def _cleanup():
    shutil.rmtree(STAGE_DIR, ignore_errors=True)
    for p in (ZIP_PATH, PENDING):
        try:
            p.unlink()
        except OSError:
            pass


def apply():
    files = sorted(p for p in STAGE_DIR.iterdir() if p.is_file()) if STAGE_DIR.is_dir() else []
    if not files:
        _say("WARN", "Neni co aplikovat (slozka _update/new je prazdna nebo chybi).")
        return None
    version = _version()
    new_names = {p.name for p in files}
    stale = sorted(p for p in APP_DIR.iterdir()
                   if p.is_file() and PY_NAME.fullmatch(p.name) and p.name not in new_names)
    shutil.rmtree(BACKUP_DIR, ignore_errors=True)
    BACKUP_DIR.mkdir(parents=True)
    touched = []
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
        _say("ERROR", f"Aktualizace selhala, vracim puvodni soubory: {type(e).__name__}: {e}")
        failed = []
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
            except FileNotFoundError:
                pass
            except OSError as err:
                failed.append(name)
                _say("WARN", f"Soubor {name} se nepodarilo vratit zpet ({err}). "
                             "Zkopiruj ho rucne ze slozky _update/backup.")
        for name in removed:
            try:
                shutil.copy2(BACKUP_DIR / name, APP_DIR / name)
            except OSError as err:
                failed.append(name)
                _say("WARN", f"Smazany soubor {name} se nepodarilo obnovit ({err}). "
                             "Zkopiruj ho rucne ze slozky _update/backup.")
        if failed:
            _say("ERROR", "Puvodni verzi se nepodarilo vratit cela, zkontroluj slozku _update/backup.")
        else:
            _say("INFO", "Puvodni verze byla vracena.")
        _write_result(False, version, str(e))
        _cleanup()
        return False
    _cleanup()
    _write_result(True, version)
    _say("INFO", "Aktualizace dokoncena" + (f" (verze {version})." if version else "."))
    return True


if __name__ == "__main__":
    res = apply()
    sys.exit(1 if res is False else 0)
