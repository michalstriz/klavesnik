"""Automatické aktualizace: kontrola nové verze, stažení, ověření a příprava souborů.

Soubory se jen připraví do _update/new. Samotnou výměnu dělá apply_update.py,
až aplikace skončí (viz start.bat), protože za běhu se vlastní soubory měnit nemají.
"""
import hashlib
import json
import re
import shutil
import urllib.request
import zipfile
from pathlib import Path

# Sem doplň svého uživatele a repozitář na GitHubu.
MANIFEST_URL = "https://github.com/michalstriz/klavesnik/releases/latest/download/latest.json"

EXIT_CODE = 42  # kód, kterým GUI řekne start.bat, že má aplikovat aktualizaci

APP_DIR = Path(__file__).resolve().parent
UPDATE_DIR = APP_DIR / "_update"
STAGE_DIR = UPDATE_DIR / "new"
ZIP_PATH = UPDATE_DIR / "update.zip"
PENDING = UPDATE_DIR / "pending.json"
RESULT = UPDATE_DIR / "result.json"

# Přepisují se jen soubory přímo v kořeni aplikace: *.py a requirements.txt.
# Nikdy config.json, venv ani start.bat.
ALLOWED = re.compile(r"[A-Za-z0-9_]+\.py|requirements\.txt")

# Bez těchto souborů by další aktualizace nebo spuštění nefungovaly, takový archiv se odmítne.
REQUIRED = ("gui.py", "updater.py", "apply_update.py")

TIMEOUT = 10
MAX_MANIFEST = 256 * 1024
MAX_ZIP = 50 * 1024 * 1024
MAX_UNPACKED = 100 * 1024 * 1024
HEADERS = {"User-Agent": "Klavesnik-updater"}


class UpdateError(Exception):
    pass


class Cancelled(Exception):
    pass


def parse_version(v):
    """'v1.0.10' -> (1, 0, 10), aby 1.0.10 bylo větší než 1.0.9."""
    nums = re.findall(r"\d+", str(v))
    if not nums:
        raise ValueError(f"Neplatná verze: {v!r}")
    return tuple(int(n) for n in nums)


def same_version(a, b):
    try:
        return parse_version(a) == parse_version(b)
    except ValueError:
        return False


def fetch_manifest():
    """Stáhne a zkontroluje latest.json."""
    req = urllib.request.Request(MANIFEST_URL, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read(MAX_MANIFEST + 1)
    if len(raw) > MAX_MANIFEST:
        raise UpdateError("latest.json je příliš velký.")
    m = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(m, dict):
        raise UpdateError("latest.json má špatný formát.")
    version = m.get("version")
    url = m.get("url")
    if not isinstance(version, str):
        raise UpdateError("latest.json: chybí version.")
    parse_version(version)
    if not isinstance(url, str) or not url.lower().startswith("https://"):
        raise UpdateError("latest.json: url musí začínat https://")
    sha = m.get("sha256")
    if isinstance(sha, str) and not sha.strip():
        sha = None
    if sha is not None and not (isinstance(sha, str) and re.fullmatch(r"[0-9a-fA-F]{64}", sha.strip())):
        raise UpdateError("latest.json: sha256 má špatný formát.")
    return {
        "version": version.strip(),
        "date": str(m.get("date") or "").strip(),
        "notes": m.get("notes") or "",
        "url": url.strip(),
        "sha256": sha.strip().lower() if sha else None,
    }


def check(current):
    """Vrátí manifest, pokud je k dispozici novější verze než current, jinak None."""
    m = fetch_manifest()
    return m if parse_version(m["version"]) > parse_version(current) else None


def notes_text(notes):
    """Poznámky z manifestu (text, nebo seznam odrážek) jako text k zobrazení."""
    if isinstance(notes, (list, tuple)):
        return "\n".join("• " + str(n).strip() for n in notes if str(n).strip())
    return str(notes).strip()


def date_text(date):
    """2026-12-20 -> 20. 12. 2026, cokoli jiného se zobrazí tak, jak je."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", date or "")
    if m:
        return f"{int(m.group(3))}. {int(m.group(2))}. {int(m.group(1))}"
    return date or ""


def cleanup():
    shutil.rmtree(STAGE_DIR, ignore_errors=True)
    for p in (ZIP_PATH, PENDING):
        try:
            p.unlink()
        except OSError:
            pass


def _extract(manifest):
    shutil.rmtree(STAGE_DIR, ignore_errors=True)
    STAGE_DIR.mkdir(parents=True)
    try:
        zf = zipfile.ZipFile(ZIP_PATH)
    except zipfile.BadZipFile:
        raise UpdateError("Stažený soubor není platný zip.")
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        names = [i.filename.replace("\\", "/") for i in infos]
        # GitHub "Source code (zip)" má všechno v jedné složce navíc, ta se odstraní
        strip = bool(names) and all("/" in n for n in names) and len({n.split("/")[0] for n in names}) == 1
        total = 0
        staged = {}
        for info, name in zip(infos, names):
            if strip:
                name = name.split("/", 1)[1]
            # jen holé názvy ze seznamu povolených: cesty s '/' nebo '..' nikdy neprojdou
            if not ALLOWED.fullmatch(name):
                continue
            total += info.file_size
            if total > MAX_UNPACKED:
                raise UpdateError("Archiv je po rozbalení příliš velký.")
            staged[name] = zf.read(info)
    missing = [n for n in REQUIRED if n not in staged]
    if missing:
        raise UpdateError("V archivu chybí " + ", ".join(missing) + ".")
    for name, data in staged.items():
        if name.endswith(".py"):
            try:
                compile(data, name, "exec")
            except SyntaxError as e:
                raise UpdateError(f"{name} v archivu je poškozený ({e.msg}).")
    for name, data in staged.items():
        (STAGE_DIR / name).write_bytes(data)
    PENDING.write_text(json.dumps({"version": manifest["version"]}), encoding="utf-8")


def download(manifest, progress=None, cancel=None):
    """Stáhne zip, ověří ho a připraví soubory do _update/new.
    progress(done, total) se volá průběžně (total může být 0, když server nepošle velikost).
    cancel je threading.Event; po jeho nastavení se stahování přeruší (Cancelled)."""
    UPDATE_DIR.mkdir(exist_ok=True)
    cleanup()
    try:
        h = hashlib.sha256()
        req = urllib.request.Request(manifest["url"], headers=HEADERS)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(ZIP_PATH, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            if total > MAX_ZIP:
                raise UpdateError("Archiv je příliš velký.")
            done = 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                done += len(chunk)
                if done > MAX_ZIP:
                    raise UpdateError("Archiv je příliš velký.")
                f.write(chunk)
                h.update(chunk)
                if progress:
                    progress(done, total)
        if manifest["sha256"] and h.hexdigest() != manifest["sha256"]:
            raise UpdateError("Kontrolní součet nesedí, stažený soubor je poškozený.")
        _extract(manifest)
    except BaseException:
        cleanup()
        raise


def take_result():
    """Výsledek poslední aplikované aktualizace (zapsal ho apply_update.py), a smaže ho."""
    try:
        data = json.loads(RESULT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        RESULT.unlink()
    except OSError:
        pass
    return data if isinstance(data, dict) else None
