import ctypes
import json
import math
import os
import platform
import random
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
import unicodedata
import urllib.error
from pathlib import Path
from tkinter import messagebox
from types import SimpleNamespace

import customtkinter as ctk
import mss
from PIL import Image, ImageDraw, ImageTk

import apply_update
import ocr
import updater
from psani import stop_flag, worker

_log_state = {"debug": False, "color": False}
_log_lock = threading.Lock()
_log_seen = set()
_LOG_COLORS = {"DEBUG": "\033[90m", "WARN": "\033[33m", "ERROR": "\033[31m"}
_cfg_notes = []


def _ascii(text):
    s = unicodedata.normalize("NFKD", str(text))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.encode("ascii", "replace").decode("ascii")


def _console_colors():
    try:
        if sys.stdout is None or not sys.stdout.isatty():
            return False
    except Exception:
        return False
    if sys.platform != "win32":
        return True
    try:
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetStdHandle.restype = ctypes.c_void_p
        kernel.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        kernel.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        handle = kernel.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


_log_state["color"] = _console_colors()


def log(level, area, msg, exc=None):
    try:
        if level == "DEBUG" and not _log_state["debug"]:
            return
        msg = " ".join(str(msg).split())
        if exc is not None:
            detail = " ".join(str(exc).split())
            msg += f" [{type(exc).__name__}" + (f": {detail}]" if detail else "]")
        lines = [(level, msg)]
        if exc is not None and _log_state["debug"] and exc.__traceback__ is not None:
            for chunk in traceback.format_exception(type(exc), exc, exc.__traceback__):
                lines.extend(("DEBUG", part) for part in chunk.rstrip().splitlines())
        stamp = time.strftime("%H:%M:%S")
        with _log_lock:
            stream = sys.stdout
            if stream is None:
                return
            for lvl, text in lines:
                line = f"[{stamp}] {lvl:<5}  [{area}] {_ascii(text)}"
                color = _LOG_COLORS.get(lvl) if _log_state["color"] else None
                stream.write((f"{color}{line}\033[0m" if color else line) + "\n")
            stream.flush()
    except Exception:
        pass


def log_once(key, level, area, msg, exc=None):
    with _log_lock:
        if key in _log_seen:
            return
        _log_seen.add(key)
    log(level, area, msg, exc)


def set_debug(flag):
    _log_state["debug"] = bool(flag)
    try:
        ocr.set_verbose(bool(flag))
    except Exception:
        pass


def _note(level, msg):
    _cfg_notes.append((level, msg))


def flush_cfg_notes():
    for level, msg in _cfg_notes:
        log(level, "Config", msg)
    _cfg_notes.clear()


DPI_MODE = "neni (jen Windows)"
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        DPI_MODE = "per-monitor"
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            DPI_MODE = "system"
        except Exception:
            DPI_MODE = "nenastaveno"


VERSION = "v1.1.1"

MSS = mss.MSS

CONFIG_PATH = Path(__file__).resolve().with_name("config.json")
DEFAULT_CONFIG = {
    "speed_min": 220,
    "speed_max": 280,
    "errors_min": 2,
    "errors_max": 5,
    "theme": "light",
    "ocr_model": "SMALL",
    "ocr_max_side": ocr.DEFAULT_MAX_SIDE,
    "check_updates": True,
    "skipped_version": "",
    "debug": False,
}
THEMES = ("light", "dark")
OCR_MODELS = ("TINY", "SMALL", "MEDIUM")
OCR_MAX_SIDE_RANGE = (400, 10000)

# Velikosti oken jako podíl monitoru, na kterém okno je (šířka, výška). Minimum je v logických
# pixelech (před škálováním Windows), horní mez je podíl monitoru, aby se okno vždy vešlo.
MAIN_PCT = (0.37, 0.69)
SETTINGS_PCT, SETTINGS_MIN = (0.265, 0.64), (540, 420)
NOTES_PCT, NOTES_MIN = (0.21, 0.23), (380, 220)
MAX_FRAC_W, MAX_FRAC_H = 0.95, 0.85
MAIN_MAX_FRAC_H = 0.93  # hlavní okno smí být vyšší, aby se na malém monitoru vešlo celé
TITLEBAR_PX, TASKBAR_PX = 40, 60  # rezerva nahoře a dole (logické px) pro titulek a hlavní panel
HINT_MS = 4000  # jak dlouho (ms) se v hlavním okně ukazuje červená hláška místo „ESC zastaví psaní“


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _tidy(v):
    v = round(float(v), 2)
    return int(v) if v == int(v) else v


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    data = {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            data = loaded
        else:
            _note("WARN", "config.json ma spatny format, pouziji se vychozi hodnoty.")
    except FileNotFoundError:
        try:
            save_config(cfg)
            _note("DEBUG", "config.json neexistoval, vytvoren s vychozimi hodnotami.")
        except OSError as e:
            _note("WARN", f"config.json se nepodarilo vytvorit ({e}).")
    except (OSError, ValueError) as e:
        _note("WARN", f"config.json se nepodarilo nacist ({e}), pouziji se vychozi hodnoty.")

    def bad(key):
        if key in data:
            _note("WARN", f"Neplatna hodnota '{key}' v config.json, pouzita vychozi ({cfg[key]!r}).")

    for key in ("speed_min", "speed_max"):
        v = data.get(key)
        if _is_num(v) and v >= 1:
            cfg[key] = _tidy(v)
        else:
            bad(key)
    for key in ("errors_min", "errors_max"):
        v = data.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            cfg[key] = v
        else:
            bad(key)

    theme = str(data.get("theme", "")).lower()
    if theme in THEMES:
        cfg["theme"] = theme
    else:
        bad("theme")
    model = str(data.get("ocr_model", "")).upper()
    if model in OCR_MODELS:
        cfg["ocr_model"] = model
    else:
        bad("ocr_model")
    side = data.get("ocr_max_side")
    if (isinstance(side, int) and not isinstance(side, bool)
            and OCR_MAX_SIDE_RANGE[0] <= side <= OCR_MAX_SIDE_RANGE[1]):
        cfg["ocr_max_side"] = side
    else:
        bad("ocr_max_side")
    for key in ("check_updates", "debug"):
        if isinstance(data.get(key), bool):
            cfg[key] = data[key]
        else:
            bad(key)
    if isinstance(data.get("skipped_version"), str):
        cfg["skipped_version"] = data["skipped_version"].strip()
    else:
        bad("skipped_version")
    return cfg


def parse_number(text):
    v = float(str(text).strip().replace(",", "."))
    if not math.isfinite(v):
        raise ValueError
    return v


def check_error_text(e):
    if isinstance(e, urllib.error.HTTPError):
        return False, f"server vratil chybu HTTP {e.code}"
    if isinstance(e, (urllib.error.URLError, OSError)):
        return True, "bez pripojeni k internetu nebo server neodpovida"
    if isinstance(e, updater.UpdateError):
        return False, str(e)
    return False, f"{type(e).__name__}: {e}"


def random_speed(cfg):
    return f"{random.uniform(cfg['speed_min'], cfg['speed_max']):.1f}"


def list_monitors(win=None):
    try:
        with MSS() as sct:
            mons = [dict(m) for m in sct.monitors[1:]]
        if mons:
            return mons
    except Exception as e:
        log_once("list_monitors", "DEBUG", "Okno",
                 "Monitory se nepodarilo zjistit, pouzit rozmer obrazovky z Tk.", e)
    w, h = (win.winfo_screenwidth(), win.winfo_screenheight()) if win is not None else (1920, 1080)
    return [{"left": 0, "top": 0, "width": w, "height": h, "is_primary": True}]


def primary_monitor(mons):
    for m in mons:
        if m.get("is_primary"):
            return m
    return mons[0]


def pick_monitor(mons, x, y):
    for m in mons:
        if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]:
            return m

    def dist(m):
        return (m["left"] + m["width"] / 2 - x) ** 2 + (m["top"] + m["height"] / 2 - y) ** 2

    return min(mons, key=dist)


def window_center(win):
    return (win.winfo_rootx() + win.winfo_width() // 2,
            win.winfo_rooty() + win.winfo_height() // 2)


def monitor_of(win, mons):
    try:
        if win.state() in ("iconic", "withdrawn"):
            return primary_monitor(mons)
        return pick_monitor(mons, *window_center(win))
    except tk.TclError:
        return primary_monitor(mons)


def win_scale(win):
    try:
        return float(win._get_window_scaling())
    except Exception as e:
        log_once("win_scale", "DEBUG", "Okno", "Skalovani okna se nepodarilo zjistit, pouzito 100 %.", e)
        return 1.0


def fit_size(mon, scale, pct_w, pct_h, min_w, min_h):
    mw, mh = mon["width"] / scale, mon["height"] / scale
    w = min(max(mw * pct_w, min_w), mw * MAX_FRAC_W)
    h = min(max(mh * pct_h, min_h), mh * MAX_FRAC_H)
    return max(int(w), 1), max(int(h), 1)


def center_on(mon, scale, w, h, cx=None, cy=None):
    pw, ph = round(w * scale), round(h * scale)
    if cx is None:
        cx = mon["left"] + mon["width"] // 2
    if cy is None:
        cy = mon["top"] + mon["height"] // 2
    x = max(mon["left"], min(cx - pw // 2, mon["left"] + mon["width"] - pw))
    y_lo = mon["top"] + round(TITLEBAR_PX * scale)
    y_hi = mon["top"] + mon["height"] - ph - round(TASKBAR_PX * scale)
    y = max(y_lo, min(cy - ph // 2, y_hi))
    return x, y


def place_window(win, root, pct, mins):
    mon = monitor_of(root, list_monitors(root))
    scale = win_scale(win)
    w, h = fit_size(mon, scale, pct[0], pct[1], mins[0], mins[1])
    x, y = center_on(mon, scale, w, h, *window_center(root))
    win.geometry(f"{w}x{h}+{x}+{y}")
    return w, h


def grab_monitor(mon):
    with MSS() as sct:
        shot = sct.grab({"left": mon["left"], "top": mon["top"],
                         "width": mon["width"], "height": mon["height"]})
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def select_region(root):
    mon = monitor_of(root, list_monitors(root))
    root.withdraw()
    try:
        root.update()
        time.sleep(0.4)
        img = grab_monitor(mon)
        return _pick_region(root, img, mon)
    finally:
        root.deiconify()


def _pick_region(root, img, mon):
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    top.geometry(f"{mon['width']}x{mon['height']}+{mon['left']}+{mon['top']}")
    top.update()
    sw, sh = top.winfo_width(), top.winfo_height()
    if sw < 10 or sh < 10:
        sw, sh = mon["width"], mon["height"]

    canvas = tk.Canvas(top, width=sw, height=sh, highlightthickness=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)
    top.photo = ImageTk.PhotoImage(img if img.size == (sw, sh) else img.resize((sw, sh)))
    canvas.create_image(0, 0, anchor="nw", image=top.photo)
    canvas.create_text(
        sw // 2, 30, fill="red", font=("Arial", 18, "bold"),
        text="Tažením myši označ oblast s textem (ESC nebo pravé tlačítko = zrušit)",
    )

    st = {"x0": 0, "y0": 0, "rect": None, "box": None}

    def cx(v):
        return max(0, min(v, sw))

    def cy(v):
        return max(0, min(v, sh))

    def press_(e):
        st["x0"], st["y0"] = cx(e.x), cy(e.y)
        st["rect"] = canvas.create_rectangle(st["x0"], st["y0"], st["x0"], st["y0"],
                                             outline="red", width=2)

    def drag(e):
        if st["rect"]:
            canvas.coords(st["rect"], st["x0"], st["y0"], cx(e.x), cy(e.y))

    def release(e):
        x1, y1 = cx(e.x), cy(e.y)
        st["box"] = (min(st["x0"], x1), min(st["y0"], y1),
                     max(st["x0"], x1), max(st["y0"], y1))
        top.destroy()

    canvas.bind("<ButtonPress-1>", press_)
    canvas.bind("<B1-Motion>", drag)
    canvas.bind("<ButtonRelease-1>", release)
    def cancel(_e=None):
        if top.winfo_exists():
            top.destroy()

    top.bind("<Escape>", cancel)
    canvas.bind("<ButtonPress-3>", cancel)
    top.focus_force()
    canvas.focus_set()
    root.wait_window(top)

    box = st["box"]
    if not box:
        log("DEBUG", "OCR", "Vyber oblasti zrusen.")
        return None
    if box[2] - box[0] < 10 or box[3] - box[1] < 10:
        log("WARN", "OCR", "Vyber je prilis maly (pod 10 px), oznac vetsi oblast.")
        return None
    sx, sy = img.width / sw, img.height / sh
    crop = img.crop((int(box[0] * sx), int(box[1] * sy),
                     int(box[2] * sx), int(box[3] * sy)))
    log("DEBUG", "OCR", f"Snimek monitoru {img.width}x{img.height} px, vybrany vyrez {crop.width}x{crop.height} px.")
    return crop


LIGHT = {
    "BG": "#FAFBFC",
    "SURFACE": "#FFFFFF",
    "TEXT": "#0F172A",
    "TEXT2": "#64748B",
    "MUTED": "#94A3B8",
    "ACCENT": "#4CA1F4",
    "ACCENT_HOVER": "#3B8DE0",
    "ACCENT_SOFT": "#E8F3FE",
    "ACCENT_SUBTLE": "#F0F7FF",
    "BORDER": "#E2E8F0",
    "BORDER_STRONG": "#CBD5E1",
    "BTN_TEXT": "#FFFFFF",
    "BTN_DISABLED_TEXT": "#64748B",
    "ERR": "#DC2626",
}
DARK = {
    "BG": "#111213",
    "SURFACE": "#18191B",
    "TEXT": "#EDEEF1",
    "TEXT2": "#ADB1B9",
    "MUTED": "#868A92",
    "ACCENT": "#76BAFE",
    "ACCENT_HOVER": "#93C9FF",
    "ACCENT_SOFT": "#1F2C3A",
    "ACCENT_SUBTLE": "#1A2430",
    "BORDER": "#2C2E32",
    "BORDER_STRONG": "#424549",
    "BTN_TEXT": "#111213",
    "BTN_DISABLED_TEXT": "#EDEEF1",
    "ERR": "#F87171",
}
PALETTES = {"light": LIGHT, "dark": DARK}


def apply_theme(name):
    globals().update(PALETTES[name])


apply_theme("light")
FONT_FAMILY = "Segoe UI" if sys.platform == "win32" else None


def draw_arrow(size=112, color=None):
    color = color or ACCENT
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = int(size * 0.11)
    r = w // 2
    x0, y0 = int(size * 0.22), int(size * 0.14)
    y1, x1 = int(size * 0.72), int(size * 0.84)
    head = int(size * 0.22)
    d.line([(x0, y0), (x0, y1), (x1, y1)], fill=color, width=w, joint="curve")
    d.line([(x1 - head, y1 - head), (x1, y1), (x1 - head, y1 + head)], fill=color, width=w, joint="curve")
    for cx, cy in ((x0, y0), (x1, y1), (x1 - head, y1 - head), (x1 - head, y1 + head)):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
    return img


def draw_gear(size=88, color=None):
    color = color or TEXT2
    s = 4
    n = size * s
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = n / 2
    r_body, r_out, r_in = n * 0.31, n * 0.45, n * 0.28
    teeth = 8

    def pt(r, a):
        return (c + r * math.cos(a), c + r * math.sin(a))

    d.ellipse((c - r_body, c - r_body, c + r_body, c + r_body), fill=color)
    for k in range(teeth):
        a = 2 * math.pi * k / teeth
        d.polygon([pt(r_in, a - 0.27), pt(r_out, a - 0.15),
                   pt(r_out, a + 0.15), pt(r_in, a + 0.27)], fill=color)
    r_hole = n * 0.14
    d.ellipse((c - r_hole, c - r_hole, c + r_hole, c + r_hole), fill=(0, 0, 0, 0))
    return img.resize((size, size), Image.LANCZOS)


def F(size, weight="normal"):
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def label(parent, text, size=13, weight="bold", color=None):
    return ctk.CTkLabel(parent, text=text, font=F(size, weight), text_color=color or TEXT2, anchor="w")


def focus_ring(widget, inner):
    inner.bind("<FocusIn>", lambda e: widget.configure(border_color=ACCENT), add="+")
    inner.bind("<FocusOut>", lambda e: widget.configure(border_color=BORDER), add="+")


def entry(parent, var, width=96):
    e = ctk.CTkEntry(parent, textvariable=var, width=width, height=36, corner_radius=6,
                     fg_color=SURFACE, border_color=BORDER, border_width=1,
                     text_color=TEXT, font=F(14), justify="center")
    focus_ring(e, e._entry)
    return e


def check(parent, text, var):
    return ctk.CTkCheckBox(parent, text=text, variable=var, font=F(14), text_color=TEXT,
                           fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=BORDER_STRONG,
                           checkmark_color=BTN_TEXT, corner_radius=6,
                           checkbox_width=20, checkbox_height=20)


def style(btn, active):
    if active:
        btn.configure(fg_color=ACCENT_SOFT, hover_color=ACCENT_SOFT, text_color=TEXT,
                      border_width=1, border_color=ACCENT)
    else:
        btn.configure(fg_color="transparent", hover_color=ACCENT_SUBTLE, text_color=TEXT2,
                      border_width=1, border_color=BORDER)


def segmented(parent, options, var, width):
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    btns = {}

    def pick(value):
        var.set(value)
        for k, b in btns.items():
            style(b, k == value)

    for i, (value, text) in enumerate(options):
        b = ctk.CTkButton(frame, text=text, width=width, height=36, corner_radius=10,
                          font=F(14, "bold"), command=lambda v=value: pick(v))
        b.pack(side="left", padx=(0 if i == 0 else 8, 0))
        btns[value] = b
    pick(var.get())
    frame.pick = pick
    return frame


def small_btn(parent, text, command, primary=False, width=90):
    if primary:
        return ctk.CTkButton(parent, text=text, width=width, height=32, corner_radius=8,
                             font=F(13, "bold"), fg_color=ACCENT, hover_color=ACCENT_HOVER,
                             text_color=BTN_TEXT, command=command)
    return ctk.CTkButton(parent, text=text, width=width, height=32, corner_radius=8,
                         font=F(13, "bold"), fg_color="transparent", hover_color=ACCENT_SUBTLE,
                         text_color=TEXT, border_width=1, border_color=BORDER_STRONG,
                         command=command)


def main():
    ocr.log = log
    updater.log = log
    cfg = load_config()
    set_debug(cfg["debug"])
    log("INFO", "Start", f"Klavesnik {VERSION} spusten" + (" (debug rezim)." if cfg["debug"] else "."))
    flush_cfg_notes()
    apply_theme(cfg["theme"])
    ctk.set_appearance_mode(cfg["theme"])

    root = ctk.CTk(fg_color=BG)
    root.title("Klávesník")

    def thread_error(args):
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "?"
        log("ERROR", "Chyba", f"Neosetrena chyba ve vlakne {name}.", args.exc_value)

    def tk_error(_exc_type, exc, _tb):
        log("ERROR", "Chyba", "Neosetrena chyba v aplikaci.", exc)

    threading.excepthook = thread_error
    root.report_callback_exception = tk_error

    def content_min(mon=None):
        scale = win_scale(root)
        root.update_idletasks()
        if mon is None:
            mon = monitor_of(root, list_monitors(root))
        need_w = math.ceil(root.winfo_reqwidth() / scale)
        need_h = math.ceil(root.winfo_reqheight() / scale)
        return (min(need_w, int(mon["width"] / scale * MAX_FRAC_W)),
                min(need_h, int(mon["height"] / scale * MAIN_MAX_FRAC_H)))

    def is_compact():
        try:
            mon = monitor_of(root, list_monitors(root))
            return mon["height"] / win_scale(root) < 720
        except Exception:
            return False

    def update_minsize():
        try:
            root.minsize(*content_min())
        except Exception:
            pass

    def fit_main():
        mon = primary_monitor(list_monitors(root))
        scale = win_scale(root)
        min_w, min_h = content_min(mon)
        w, h = fit_size(mon, scale, MAIN_PCT[0], MAIN_PCT[1], min_w, min_h)
        h = min(max(h, min_h), int(mon["height"] / scale * MAIN_MAX_FRAC_H))
        x, y = center_on(mon, scale, w, h)
        root.minsize(min_w, min_h)
        root.geometry(f"{w}x{h}+{x}+{y}")

    def log_environment():
        log("DEBUG", "Start", f"Python {platform.python_version()}, "
                              f"{platform.system()} {platform.release()}, DPI rezim: {DPI_MODE}.")
        log("DEBUG", "Start", f"Config: {CONFIG_PATH}")
        log("DEBUG", "Start", "Nastaveni: " + json.dumps(cfg, ensure_ascii=False))
        for i, m in enumerate(list_monitors(root), 1):
            log("DEBUG", "Start", f"Monitor {i}: {m['width']}x{m['height']} px na ({m['left']}, {m['top']})"
                                  + (", primarni." if m.get("is_primary") else "."))
        log("DEBUG", "Start", f"Skalovani oken {win_scale(root) * 100:.0f} %, "
                              f"kompaktni rezim: {'ano' if is_compact() else 'ne'}.")

    W = SimpleNamespace()

    append_var = tk.BooleanVar(value=False)
    natural_var = tk.BooleanVar(value=True)
    mode_var = tk.StringVar(value="cpm")
    dur_var = tk.StringVar(value="60")
    cpm_var = tk.StringVar(value=random_speed(cfg))
    err_var = tk.StringVar(value=str(random.randint(min(cfg["errors_min"], cfg["errors_max"]), max(cfg["errors_min"], cfg["errors_max"]))))
    cnt_var = tk.StringVar(value="5")

    ocr_state = {"pending": 0}
    OCR_LABEL = "Načíst z obrazovky (OCR)"
    HINT_TEXT = "ESC zastaví psaní"
    hint_job = {"id": None}

    def reset_hint():
        hint_job["id"] = None
        try:
            W.hint.configure(text=HINT_TEXT, text_color=MUTED)
        except Exception:
            pass

    def flash_error(text):
        try:
            W.hint.configure(text=text, text_color=ERR)
        except Exception:
            return
        if hint_job["id"] is not None:
            root.after_cancel(hint_job["id"])
        hint_job["id"] = root.after(HINT_MS, reset_hint)

    upd = {"manifest": None, "state": "idle", "cancel": threading.Event()}
    restart = {"go": False}

    dim = {"n": 0, "w": None, "photo": None}

    def dim_on():
        dim["n"] += 1
        if dim["n"] != 1:
            return
        try:
            root.update()
            box = {"left": root.winfo_rootx(), "top": root.winfo_rooty(),
                   "width": root.winfo_width(), "height": root.winfo_height()}
            with MSS() as sct:
                shot = sct.grab(box)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            img = Image.blend(img, Image.new("RGB", img.size, "black"), 0.45)
            dim["photo"] = ImageTk.PhotoImage(img)
            lab = tk.Label(root, image=dim["photo"], borderwidth=0, highlightthickness=0, cursor="arrow")
            lab.place(x=0, y=0, relwidth=1, relheight=1)
            lab.lift()
            dim["w"] = lab
            root.update_idletasks()
        except Exception as e:
            log_once("dim", "DEBUG", "Okno", "Ztmaveni pozadi se nepodarilo.", e)
            dim["w"] = None

    def dim_off():
        dim["n"] = max(dim["n"] - 1, 0)
        if dim["n"] == 0:
            if dim["w"] is not None:
                try:
                    dim["w"].destroy()
                except tk.TclError:
                    pass
            dim["w"] = None
            dim["photo"] = None


    def build_ui():
        old_text = W.box.get("1.0", "end-1c") if getattr(W, "box", None) else ""
        for child in root.winfo_children():
            child.destroy()
        root.configure(fg_color=BG)
        compact = is_compact()
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=0)
        root.grid_rowconfigure(2, weight=1)

        W.banner = ctk.CTkFrame(root, fg_color=ACCENT_SOFT, border_color=ACCENT, border_width=1,
                                corner_radius=12)
        W.banner.grid(row=0, column=0, sticky="ew", padx=32, pady=(18, 0))
        W.progress = None
        W.pct = None

        def card(row, **kw):
            c = ctk.CTkFrame(root, fg_color=SURFACE, border_color=BORDER, border_width=1, corner_radius=16)
            c.grid(row=row, column=0, padx=32, **kw)
            c.grid_columnconfigure(0, weight=1)
            return c

        head = ctk.CTkFrame(root, fg_color="transparent")
        head.grid(row=1, column=0, sticky="ew", padx=32, pady=(8, 6) if compact else (18, 10))
        logo = ctk.CTkFrame(head, fg_color="transparent")
        logo.pack(anchor="w")
        W.arrow = ctk.CTkImage(light_image=draw_arrow(), size=(30, 30))
        ctk.CTkLabel(logo, text="", image=W.arrow).pack(side="left", padx=(0, 10))
        ctk.CTkLabel(logo, text="Klávesník", font=F(28, "bold"), text_color=TEXT).pack(side="left")
        ctk.CTkLabel(logo, text=".", font=F(28, "bold"), text_color=ACCENT).pack(side="left")
        if not compact:
            label(head, "Napíše text za tebe, v tempu a s překlepy, které si nastavíš.", 14, "normal", TEXT2).pack(anchor="w", pady=(6, 0))

        W.gear = ctk.CTkImage(light_image=draw_gear(), size=(22, 22))
        ctk.CTkButton(head, text="", image=W.gear, width=40, height=40, corner_radius=10,
                      fg_color="transparent", hover_color=ACCENT_SOFT,
                      border_width=1, border_color=BORDER,
                      command=open_settings).place(relx=1.0, y=0, anchor="ne")

        c1 = card(2, sticky="nsew", pady=(0, 10))
        c1.grid_rowconfigure(1, weight=1)
        top = ctk.CTkFrame(c1, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=24, pady=(14, 8))
        label(top, "Text k napsání", 15, "bold", TEXT).pack(side="left")
        W.ocr_btn = ctk.CTkButton(top, text=OCR_LABEL, height=34, corner_radius=10, font=F(13, "bold"),
                                  fg_color="transparent", hover_color=ACCENT_SOFT, border_width=1,
                                  border_color=BORDER_STRONG, text_color=TEXT, text_color_disabled=MUTED,
                                  command=do_ocr)
        W.ocr_btn.pack(side="right")
        if ocr_state["pending"]:
            W.ocr_btn.configure(state="disabled", text="OCR se načítá…")

        W.box = ctk.CTkTextbox(c1, fg_color=BG, border_width=1, border_color=BORDER, corner_radius=10,
                               text_color=TEXT, font=F(14), wrap="word", height=90,
                               scrollbar_button_color=BORDER_STRONG, scrollbar_button_hover_color=MUTED)
        W.box.grid(row=1, column=0, sticky="nsew", padx=24)
        try:
            W.box._textbox.configure(padx=12, pady=10, insertbackground=TEXT,
                                     selectbackground=ACCENT_SOFT, selectforeground=TEXT)
            focus_ring(W.box, W.box._textbox)
        except Exception:
            pass
        if old_text:
            W.box.insert("1.0", old_text)

        opt = ctk.CTkFrame(c1, fg_color="transparent")
        opt.grid(row=2, column=0, sticky="ew", padx=24, pady=(10, 14))
        check(opt, "Připojit k existujícímu textu", append_var).grid(row=0, column=0, sticky="w")

        c2 = card(3, sticky="ew", pady=(0, 10))
        label(c2, "Tempo", 13, "bold", TEXT2).grid(row=0, column=0, sticky="w", padx=24, pady=(14, 6))
        tempo = ctk.CTkFrame(c2, fg_color="transparent")
        tempo.grid(row=1, column=0, sticky="w", padx=24)

        def mode_button(text, m):
            return ctk.CTkButton(tempo, text=text, width=120, height=36, corner_radius=10,
                                 font=F(14, "bold"), command=lambda: set_mode(m))

        btn_cpm = mode_button("Rychlost", "cpm")
        btn_sec = mode_button("Doba psaní", "sec")
        btn_cpm.pack(side="left")
        btn_sec.pack(side="left", padx=(8, 22))
        dur_entry = entry(tempo, dur_var)
        cpm_entry = entry(tempo, cpm_var)
        unit = label(tempo, "", 14, "normal", TEXT2)

        def set_mode(m):
            mode_var.set(m)
            style(btn_cpm, m == "cpm")
            style(btn_sec, m == "sec")
            for w in (dur_entry, cpm_entry, unit):
                w.pack_forget()
            if m == "sec":
                dur_entry.pack(side="left")
                unit.configure(text="sekund")
            else:
                cpm_entry.pack(side="left")
                unit.configure(text="úhozů za minutu")
            unit.pack(side="left", padx=(10, 0))

        more = ctk.CTkFrame(c2, fg_color="transparent")
        more.grid(row=2, column=0, sticky="w", padx=24, pady=(12, 0))
        label(more, "Počet chyb", 13, "bold", TEXT2).grid(row=0, column=0, sticky="w")
        label(more, "Odpočet před startem (s)", 13, "bold", TEXT2).grid(row=0, column=1, sticky="w", padx=(32, 0))
        entry(more, err_var).grid(row=1, column=0, sticky="w", pady=(6, 0))
        entry(more, cnt_var).grid(row=1, column=1, sticky="w", padx=(32, 0), pady=(6, 0))

        nat = ctk.CTkFrame(c2, fg_color="transparent")
        nat.grid(row=3, column=0, sticky="w", padx=24, pady=(12, 14))
        check(nat, "Přirozené psaní", natural_var).pack(anchor="w")
        if not compact:
            label(nat, "Nepravidelný rytmus, pauzy po interpunkci a různé druhy překlepů.",
                  13, "normal", TEXT2).pack(anchor="w", padx=(30, 0), pady=(4, 0))

        foot = ctk.CTkFrame(root, fg_color="transparent")
        foot.grid(row=4, column=0, sticky="ew", padx=32, pady=(0, 14))
        foot.grid_columnconfigure(0, weight=1)
        W.start_btn = ctk.CTkButton(foot, text="Start", height=48, corner_radius=10, font=F(16, "bold"),
                                    fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=BTN_TEXT,
                                    text_color_disabled=BTN_DISABLED_TEXT, command=start)
        W.start_btn.grid(row=0, column=0, columnspan=2, sticky="ew")
        if typing["active"]:
            W.start_btn.configure(state="disabled", text="Píše se…", fg_color=BORDER_STRONG)
        W.hint = label(foot, HINT_TEXT, 13, "normal", MUTED)
        W.hint.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        ctk.CTkLabel(root, text=VERSION, font=F(11), text_color=MUTED).place(
            relx=1.0, rely=1.0, anchor="se", x=-12, y=-6)

        set_mode(mode_var.get())
        render_banner()


    def render_banner():
        draw_banner()
        update_minsize()

    def draw_banner():
        bar = W.banner
        for c in bar.winfo_children():
            c.destroy()
        W.progress = None
        W.pct = None
        m = upd["manifest"]
        if upd["state"] == "idle" or not m:
            bar.grid_remove()
            return
        bar.grid()
        inner = ctk.CTkFrame(bar, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=10)
        if upd["state"] == "available":
            ctk.CTkLabel(inner, text=f"Dostupná nová verze {m['version']}", font=F(14, "bold"),
                         text_color=TEXT).pack(side="left")
            small_btn(inner, "Aktualizovat", update_click, primary=True, width=110).pack(side="right")
            small_btn(inner, "Později", update_later, width=80).pack(side="right", padx=(0, 8))
            small_btn(inner, "Přeskočit verzi", update_skip, width=120).pack(side="right", padx=(0, 8))
            small_btn(inner, "Co je nového", show_notes, width=110).pack(side="right", padx=(0, 8))
        else:
            ctk.CTkLabel(inner, text=f"Stahuji {m['version']}…", font=F(14, "bold"),
                         text_color=TEXT).pack(side="left")
            small_btn(inner, "Zrušit", upd["cancel"].set, width=80).pack(side="right")
            W.pct = ctk.CTkLabel(inner, text="0 %", font=F(13), text_color=TEXT2, width=48, anchor="e")
            W.pct.pack(side="right", padx=(0, 12))
            W.progress = ctk.CTkProgressBar(inner, height=8, fg_color=BORDER, progress_color=ACCENT)
            W.progress.pack(side="left", fill="x", expand=True, padx=16)
            W.progress.set(0)

    def show_notes():
        m = upd["manifest"]
        if not m:
            return
        dim_on()
        win = ctk.CTkToplevel(root, fg_color=BG)
        win.title("Co je nového")
        win.resizable(False, False)
        win.transient(root)
        place_window(win, root, NOTES_PCT, NOTES_MIN)
        win.grid_columnconfigure(0, weight=1)
        win.grid_rowconfigure(1, weight=1)
        closed = []

        def close():
            if closed:
                return
            closed.append(1)
            try:
                win.grab_release()
            except Exception:
                pass
            win.destroy()
            dim_off()

        head_txt = m["version"] + (f"  ·  {updater.date_text(m['date'])}" if m["date"] else "")
        ctk.CTkLabel(win, text=head_txt, font=F(17, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=0, sticky="w", padx=22, pady=(16, 8))
        box = ctk.CTkTextbox(win, fg_color=SURFACE, border_width=1, border_color=BORDER, corner_radius=10,
                             text_color=TEXT, font=F(14), wrap="word")
        box.grid(row=1, column=0, sticky="nsew", padx=22)
        box.insert("1.0", updater.notes_text(m["notes"]) or "Bez poznámek k vydání.")
        box.configure(state="disabled")
        small_btn(win, "Zavřít", close, width=100).grid(row=2, column=0, sticky="e", padx=22, pady=12)
        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())

        def modal():
            try:
                if win.winfo_exists() and not closed:
                    win.lift()
                    win.focus_force()
                    win.grab_set()
            except Exception:
                pass

        win.after(150, modal)

    def update_later():
        upd["state"] = "idle"
        render_banner()

    def update_skip():
        m = upd["manifest"]
        if m:
            cfg["skipped_version"] = m["version"]
            try:
                save_config(cfg)
                log("DEBUG", "Aktualizace", f"Verze {m['version']} se nebude nabizet.")
            except OSError as e:
                log("WARN", "Config", "Preskocenou verzi se nepodarilo ulozit do config.json.", e)
        upd["state"] = "idle"
        render_banner()

    def apply_check_result(m, manual):
        if upd["state"] == "downloading":
            return
        if m and (manual or not updater.same_version(m["version"], cfg["skipped_version"])):
            upd["manifest"] = m
            upd["state"] = "available"
            log("DEBUG", "Aktualizace", f"Dostupna nova verze {m['version']}.")
        else:
            upd["state"] = "idle"
            if m:
                log("DEBUG", "Aktualizace", f"Verze {m['version']} je preskocena, nenabizi se.")
            else:
                log("DEBUG", "Aktualizace", "Je nainstalovana nejnovejsi verze.")
        render_banner()

    def check_updates_bg():
        def run():
            try:
                m = updater.check(VERSION)
            except Exception as e:
                offline, text = check_error_text(e)
                log("DEBUG" if offline else "WARN", "Aktualizace", f"Kontrola pri startu selhala: {text}.")
                return
            root.after(0, lambda: apply_check_result(m, False))

        threading.Thread(target=run, daemon=True).start()

    def update_click():
        m = upd["manifest"]
        if not m or upd["state"] != "available":
            return
        if typing["active"]:
            log("WARN", "Aktualizace", "Prave se pise, aktualizovat jde az po dopsani.")
            return
        if W.box.get("1.0", "end-1c").strip():
            dim_on()
            try:
                ok = messagebox.askyesno("Aktualizace",
                                         "V poli je text, po restartu zmizí. Pokračovat?",
                                         parent=root)
            finally:
                dim_off()
            if not ok:
                return
        upd["cancel"].clear()
        upd["state"] = "downloading"
        render_banner()
        log("DEBUG", "Aktualizace", f"Stahuji verzi {m['version']}.")

        def progress(done, total):
            if total:
                frac = min(done / total, 1.0)
                root.after(0, lambda: set_progress(frac))

        def run():
            try:
                updater.download(m, progress, upd["cancel"])
                root.after(0, update_ready)
            except updater.Cancelled:
                root.after(0, lambda: update_failed("Stahovani zruseno.", "DEBUG"))
            except updater.UpdateError as e:
                msg = f"Aktualizace se nezdarila: {e}"
                root.after(0, lambda: update_failed(msg))
            except Exception as e:
                exc = e
                root.after(0, lambda: update_failed("Aktualizace se nezdarila.", "ERROR", exc))

        threading.Thread(target=run, daemon=True).start()

    def set_progress(frac):
        try:
            if W.progress is not None:
                W.progress.set(frac)
                W.pct.configure(text=f"{int(frac * 100)} %")
        except tk.TclError:
            pass

    def update_failed(msg, level="ERROR", exc=None):
        upd["state"] = "available"
        render_banner()
        log(level, "Aktualizace", msg, exc)

    def update_ready():
        log("INFO", "Aktualizace", "Aktualizace stazena, restartuji aplikaci.")
        restart["go"] = True
        root.destroy()


    settings_win = {"w": None}

    def open_settings():
        old = settings_win["w"]
        if old is not None and old.winfo_exists():
            old.deiconify()
            old.lift()
            old.focus_force()
            return

        dim_on()
        win = ctk.CTkToplevel(root, fg_color=BG)
        settings_win["w"] = win
        win.title("Nastavení")
        win.resizable(False, False)
        win.transient(root)
        win.grid_columnconfigure(0, weight=1)
        win.grid_rowconfigure(1, weight=1)
        place_window(win, root, SETTINGS_PCT, SETTINGS_MIN)

        def num(v):
            return f"{v:g}"

        sp_min = tk.StringVar(value=num(cfg["speed_min"]))
        sp_max = tk.StringVar(value=num(cfg["speed_max"]))
        er_min = tk.StringVar(value=str(cfg["errors_min"]))
        er_max = tk.StringVar(value=str(cfg["errors_max"]))
        theme_v = tk.StringVar(value=cfg["theme"])
        model_v = tk.StringVar(value=cfg["ocr_model"])
        side_v = tk.StringVar(value=str(cfg["ocr_max_side"]))
        chk_v = tk.BooleanVar(value=cfg["check_updates"])
        debug_v = tk.BooleanVar(value=cfg["debug"])
        upd_msg = tk.StringVar(value=f"Nainstalovaná verze: {VERSION}")
        msg = tk.StringVar(value="")

        body = ctk.CTkScrollableFrame(win, fg_color="transparent", corner_radius=0,
                                      scrollbar_button_color=BORDER_STRONG,
                                      scrollbar_button_hover_color=MUTED)
        body.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        body.grid_columnconfigure(0, weight=1)

        def panel(row, pady):
            p = ctk.CTkFrame(body, fg_color=SURFACE, border_color=BORDER, border_width=1, corner_radius=16)
            p.grid(row=row, column=0, sticky="ew", padx=28, pady=pady)
            p.grid_columnconfigure(0, weight=1)
            return p

        ctk.CTkLabel(win, text="Nastavení", font=F(24, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=0, sticky="w", padx=30, pady=(14, 8))

        p1 = panel(1, (0, 8))
        label(p1, "Hodnoty při spuštění", 15, "bold", TEXT).grid(row=0, column=0, sticky="w", padx=24, pady=(12, 2))
        ctk.CTkLabel(p1, text="Při každém spuštění aplikace se do hlavního okna vybere náhodná hodnota "
                              "z rozsahu.",
                     font=F(13), text_color=TEXT2, anchor="w", justify="left", wraplength=440).grid(
            row=1, column=0, sticky="w", padx=24, pady=(0, 8))
        rows = ctk.CTkFrame(p1, fg_color="transparent")
        rows.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 12))
        rows.grid_columnconfigure(0, weight=1)

        def range_row(r, title, v1, v2):
            pad = (8, 0) if r else (0, 0)
            label(rows, title, 14, "normal", TEXT).grid(row=r, column=0, sticky="w", pady=pad)
            label(rows, "od", 13, "normal", TEXT2).grid(row=r, column=1, padx=(16, 8), pady=pad)
            entry(rows, v1, 80).grid(row=r, column=2, pady=pad)
            label(rows, "do", 13, "normal", TEXT2).grid(row=r, column=3, padx=(16, 8), pady=pad)
            entry(rows, v2, 80).grid(row=r, column=4, pady=pad)

        range_row(0, "Rychlost (úhozy za minutu)", sp_min, sp_max)
        range_row(1, "Počet chyb", er_min, er_max)

        p2 = panel(2, (0, 8))
        label(p2, "Vzhled", 15, "bold", TEXT).grid(row=0, column=0, sticky="w", padx=24, pady=(12, 6))
        trow = ctk.CTkFrame(p2, fg_color="transparent")
        trow.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 12))
        trow.grid_columnconfigure(0, weight=1)
        label(trow, "Barevný motiv", 14, "normal", TEXT).grid(row=0, column=0, sticky="w")
        theme_seg = segmented(trow, (("light", "Světlý"), ("dark", "Tmavý")), theme_v, 100)
        theme_seg.grid(row=0, column=1, sticky="e")

        pu = panel(3, (0, 8))
        label(pu, "Aktualizace", 15, "bold", TEXT).grid(row=0, column=0, sticky="w", padx=24, pady=(12, 6))
        urow = ctk.CTkFrame(pu, fg_color="transparent")
        urow.grid(row=1, column=0, sticky="ew", padx=24)
        urow.grid_columnconfigure(0, weight=1)
        check(urow, "Kontrolovat aktualizace při spuštění", chk_v).grid(row=0, column=0, sticky="w")
        check_btn = small_btn(urow, "Zkontrolovat teď", None, width=140)
        check_btn.grid(row=0, column=1, sticky="e")
        ctk.CTkLabel(pu, textvariable=upd_msg, font=F(13), text_color=TEXT2, anchor="w",
                     justify="left", wraplength=440).grid(row=2, column=0, sticky="w", padx=24, pady=(6, 12))

        def check_now():
            check_btn.configure(state="disabled", text="Kontroluji…")
            upd_msg.set("")

            def run():
                try:
                    m, err = updater.check(VERSION), ""
                except Exception as e:
                    offline, text = check_error_text(e)
                    m = None
                    err = ("Kontrola selhala. Zkontroluj připojení k internetu." if offline
                           else "Kontrola selhala. Zkus to později.")
                    log("WARN", "Aktualizace", f"Kontrola selhala: {text}.")

                def finish():
                    if not err:
                        apply_check_result(m, True)
                    if win.winfo_exists():
                        check_btn.configure(state="normal", text="Zkontrolovat teď")
                        if err:
                            upd_msg.set(err)
                        elif m:
                            upd_msg.set(f"Je dostupná verze {m['version']}. Nabídka je v hlavním okně.")
                        else:
                            upd_msg.set(f"Používáš nejnovější verzi ({VERSION}).")

                root.after(0, finish)

            threading.Thread(target=run, daemon=True).start()

        check_btn.configure(command=check_now)

        label(body, "Pokročilé nastavení", 12, "bold", MUTED).grid(
            row=4, column=0, sticky="w", padx=32, pady=(0, 4))
        p3 = panel(5, (0, 8))
        mrow = ctk.CTkFrame(p3, fg_color="transparent")
        mrow.grid(row=0, column=0, sticky="ew", padx=24, pady=(12, 8))
        mrow.grid_columnconfigure(0, weight=1)
        label(mrow, "OCR model", 14, "normal", TEXT).grid(row=0, column=0, sticky="w")
        model_seg = segmented(mrow, tuple((m, m) for m in OCR_MODELS), model_v, 84)
        model_seg.grid(row=0, column=1, sticky="e")

        srow = ctk.CTkFrame(p3, fg_color="transparent")
        srow.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 8))
        srow.grid_columnconfigure(0, weight=1)
        label(srow, "Max. velikost obrazu pro OCR (px)", 14, "normal", TEXT).grid(row=0, column=0, sticky="w")
        entry(srow, side_v, 90).grid(row=0, column=1, sticky="e")

        drow = ctk.CTkFrame(p3, fg_color="transparent")
        drow.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 14))
        check(drow, "Debug režim (podrobné výpisy do terminálu)", debug_v).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(win, textvariable=msg, font=F(13), text_color=ERR, anchor="w",
                     justify="left", wraplength=470).grid(row=2, column=0, sticky="ew", padx=32, pady=(4, 0))

        def collect():
            try:
                s1, s2 = parse_number(sp_min.get()), parse_number(sp_max.get())
            except ValueError:
                return None, "Rychlost zadej jako číslo (může být desetinné, např. 250,5)."
            try:
                e1, e2 = int(er_min.get()), int(er_max.get())
            except ValueError:
                return None, "Počet chyb zadej jako celé číslo."
            if s1 < 1 or s2 < 1:
                return None, "Rychlost musí být alespoň 1 úhoz za minutu."
            if e1 < 0 or e2 < 0:
                return None, "Počet chyb nemůže být záporný."
            lo, hi = OCR_MAX_SIDE_RANGE
            try:
                side = int(side_v.get())
            except ValueError:
                side = None
            if side is None or not lo <= side <= hi:
                return None, f"Max. velikost obrazu zadej jako celé číslo od {lo} do {hi}."
            return {"speed_min": _tidy(s1), "speed_max": _tidy(s2), "errors_min": e1, "errors_max": e2,
                    "theme": theme_v.get(), "ocr_model": model_v.get(), "ocr_max_side": side,
                    "check_updates": bool(chk_v.get()), "debug": bool(debug_v.get())}, ""

        closed = []

        def close():
            if closed:
                return
            closed.append(1)
            try:
                win.grab_release()
            except Exception:
                pass
            win.destroy()
            settings_win["w"] = None
            dim_off()

        def save():
            new, err = collect()
            if new is None:
                msg.set(err)
                return
            try:
                save_config({**cfg, **new})
            except OSError as e:
                msg.set(f"Nepodařilo se uložit config.json: {e}")
                log("ERROR", "Config", "Nastaveni se nepodarilo ulozit do config.json.", e)
                return
            theme_changed = new["theme"] != cfg["theme"]
            ocr_changed = (new["ocr_model"] != cfg["ocr_model"]
                           or new["ocr_max_side"] != cfg["ocr_max_side"])
            debug_changed = new["debug"] != cfg["debug"]
            changed = [k for k in new if new[k] != cfg[k]]
            cfg.update(new)
            set_debug(cfg["debug"])
            close()
            log("DEBUG", "Config", "Nastaveni ulozeno"
                + (f" (zmeneno: {', '.join(changed)})." if changed else " (beze zmen)."))
            if debug_changed:
                log("INFO", "Start", "Debug rezim zapnut." if cfg["debug"] else "Debug rezim vypnut.")
                if cfg["debug"]:
                    log_environment()
            if theme_changed:
                apply_theme(cfg["theme"])
                ctk.set_appearance_mode(cfg["theme"])
                build_ui()
            if ocr_changed:
                start_ocr_load(cfg["ocr_model"], cfg["ocr_max_side"])

        def reset():
            d = DEFAULT_CONFIG
            sp_min.set(num(d["speed_min"]))
            sp_max.set(num(d["speed_max"]))
            er_min.set(str(d["errors_min"]))
            er_max.set(str(d["errors_max"]))
            theme_seg.pick(d["theme"])
            model_seg.pick(d["ocr_model"])
            side_v.set(str(d["ocr_max_side"]))
            chk_v.set(d["check_updates"])
            debug_v.set(d["debug"])
            msg.set("")

        bar = ctk.CTkFrame(win, fg_color="transparent")
        bar.grid(row=3, column=0, sticky="ew", padx=28, pady=(8, 14))
        bar.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(bar, text="Obnovit výchozí", width=140, height=40, corner_radius=10,
                      font=F(13, "bold"), fg_color="transparent", hover_color=ACCENT_SUBTLE,
                      border_width=1, border_color=BORDER_STRONG, text_color=TEXT2,
                      command=reset).grid(row=0, column=0)
        ctk.CTkButton(bar, text="Zrušit", width=100, height=40, corner_radius=10,
                      font=F(14, "bold"), fg_color="transparent", hover_color=ACCENT_SUBTLE,
                      border_width=1, border_color=BORDER_STRONG, text_color=TEXT,
                      command=close).grid(row=0, column=2, padx=(0, 8))
        ctk.CTkButton(bar, text="Uložit", width=110, height=40, corner_radius=10,
                      font=F(14, "bold"), fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      text_color=BTN_TEXT, command=save).grid(row=0, column=3)

        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())

        def modal():
            try:
                if win.winfo_exists():
                    win.lift()
                    win.focus_force()
                    win.grab_set()
            except Exception:
                pass

        win.after(200, modal)


    typing = {"active": False}

    def set_start_idle():
        typing["active"] = False
        W.start_btn.configure(state="normal", text="Start", fg_color=ACCENT)

    def done():
        root.after(0, set_start_idle)

    def insert_text(txt):
        if append_var.get() and W.box.get("1.0", "end-1c").strip():
            W.box.insert("end", "\n" + txt)
        else:
            W.box.delete("1.0", "end")
            W.box.insert("1.0", txt)
        W.ocr_btn.configure(state="normal")

    def ocr_thread(img):
        t0 = time.perf_counter()
        try:
            txt = ocr.read_text(img)
        except Exception as e:
            log("ERROR", "OCR", "Cteni textu selhalo.", e)
            root.after(0, lambda: W.ocr_btn.configure(state="normal"))
            return
        if not txt:
            log("WARN", "OCR", "Nic se nepodarilo precist - zkus oznacit vetsi oblast.")
            root.after(0, lambda: W.ocr_btn.configure(state="normal"))
        else:
            log("DEBUG", "OCR", f"Precteno {len(txt)} znaku za {time.perf_counter() - t0:.1f} s.")
            root.after(0, lambda: insert_text(txt))

    def do_ocr():
        W.ocr_btn.configure(state="disabled")
        try:
            img = select_region(root)
        except Exception as e:
            log("ERROR", "OCR", "Snimek obrazovky se nepodarilo porizit.", e)
            W.ocr_btn.configure(state="normal")
            return
        if img is None:
            W.ocr_btn.configure(state="normal")
            return
        threading.Thread(target=ocr_thread, args=(img,), daemon=True).start()

    def ocr_loaded():
        ocr_state["pending"] -= 1
        if ocr_state["pending"]:
            return
        W.ocr_btn.configure(state="normal", text=OCR_LABEL)

    def start_ocr_load(model, max_side):
        ocr_state["pending"] += 1
        W.ocr_btn.configure(state="disabled", text="OCR se načítá…")

        def run():
            try:
                ocr.load(model, max_side)
            except ImportError as e:
                log("ERROR", "OCR", "OCR neni nainstalovane (pip install rapidocr onnxruntime).", e)
            except Exception as e:
                log("ERROR", "OCR", "OCR se nepodarilo nacist.", e)
            root.after(0, ocr_loaded)

        threading.Thread(target=run, daemon=True).start()

    def start():
        def fail(msg):
            log("WARN", "Psani", msg)
            flash_error(msg)

        if upd["state"] == "downloading":
            fail("Stahuje se aktualizace, počkej na dokončení.")
            return
        text = W.box.get("1.0", "end-1c")
        if not text.strip():
            fail("Nejdřív vlož nebo načti nějaký text.")
            return
        mode = mode_var.get()

        def bad(field, hint):
            fail(f"Chybné číslo v poli „{field}“ ({hint}).")

        try:
            value = parse_number(cpm_var.get() if mode == "cpm" else dur_var.get())
            if value <= 0:
                raise ValueError
        except ValueError:
            bad("Rychlost" if mode == "cpm" else "Doba psaní", "kladné číslo")
            return
        try:
            mistakes = int(err_var.get())
            if mistakes < 0:
                raise ValueError
        except ValueError:
            bad("Počet chyb", "celé číslo od 0")
            return
        try:
            countdown = int(cnt_var.get())
            if countdown < 0:
                raise ValueError
        except ValueError:
            bad("Odpočet před startem", "celé číslo od 0")
            return
        stop_flag.clear()
        typing["active"] = True
        W.start_btn.configure(state="disabled", text="Píše se…", fg_color=BORDER_STRONG)
        log("DEBUG", "Psani", f"Start: {len(text)} znaku, rezim {mode}, hodnota {value:g}, chyb {mistakes}, "
                              f"odpocet {countdown} s, prirozene: {'ano' if natural_var.get() else 'ne'}.")
        threading.Thread(
            target=worker,
            args=(text, mode, value, mistakes, countdown, natural_var.get(), log, done),
            daemon=True,
        ).start()

    build_ui()
    fit_main()
    if cfg["debug"]:
        log_environment()
    start_ocr_load(cfg["ocr_model"], cfg["ocr_max_side"])

    res = updater.take_result()
    if res:
        if res.get("ok"):
            log("INFO", "Aktualizace", f"Aplikace byla aktualizovana na {res.get('version') or VERSION}.")
        else:
            log("ERROR", "Aktualizace", "Aktualizace se nezdarila, vracena puvodni verze"
                + (f" ({res['error']})." if res.get("error") else "."))
    if cfg["check_updates"]:
        check_updates_bg()

    root.mainloop()
    log("DEBUG", "Start", "Hlavni okno zavreno.")

    if restart["go"]:
        if os.environ.get("KLAVESNIK_LAUNCHER"):
            sys.exit(updater.EXIT_CODE)
        apply_update.apply()
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())],
                         cwd=str(Path(__file__).resolve().parent))


if __name__ == "__main__":
    main()
