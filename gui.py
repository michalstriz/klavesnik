import ctypes
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
import tkinter as tk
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

if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

VERSION = "v1.1.0"

# mss.MSS je nový název, mss.mss je zastaralý (vypisuje DeprecationWarning)
MSS = getattr(mss, "MSS", None) or mss.mss

CONFIG_PATH = Path(__file__).resolve().with_name("config.json")
DEFAULT_CONFIG = {
    "speed_min": 220,
    "speed_max": 280,
    "errors_min": 2,
    "errors_max": 5,
    "theme": "light",
    "ocr_model": "SMALL",
    "check_updates": True,
    "skipped_version": "",
}
THEMES = ("light", "dark")
OCR_MODELS = ("TINY", "SMALL", "MEDIUM")


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _tidy(v):
    """Celé číslo uloží jako int (220), jinak zaokrouhlí na 2 desetinná místa (220.5)."""
    v = round(float(v), 2)
    return int(v) if v == int(v) else v


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")


def load_config():
    """Načte config.json. Chybějící nebo neplatné hodnoty nahradí výchozími.
    Když soubor neexistuje, vytvoří ho. Poškozený soubor nepřepisuje."""
    cfg = dict(DEFAULT_CONFIG)
    data = {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            data = loaded
    except FileNotFoundError:
        try:
            save_config(cfg)
        except OSError:
            pass
    except (OSError, ValueError):
        pass

    for key in ("speed_min", "speed_max"):
        v = data.get(key)
        if _is_num(v) and v >= 1:
            cfg[key] = _tidy(v)
    for key in ("errors_min", "errors_max"):
        v = data.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            cfg[key] = v
    if cfg["speed_min"] > cfg["speed_max"]:
        cfg["speed_min"], cfg["speed_max"] = cfg["speed_max"], cfg["speed_min"]
    if cfg["errors_min"] > cfg["errors_max"]:
        cfg["errors_min"], cfg["errors_max"] = cfg["errors_max"], cfg["errors_min"]

    theme = str(data.get("theme", "")).lower()
    if theme in THEMES:
        cfg["theme"] = theme
    model = str(data.get("ocr_model", "")).upper()
    if model in OCR_MODELS:
        cfg["ocr_model"] = model
    if isinstance(data.get("check_updates"), bool):
        cfg["check_updates"] = data["check_updates"]
    if isinstance(data.get("skipped_version"), str):
        cfg["skipped_version"] = data["skipped_version"].strip()
    return cfg


def parse_number(text):
    """Převede text na číslo, povolí i desetinnou čárku."""
    v = float(str(text).strip().replace(",", "."))
    if not math.isfinite(v):
        raise ValueError
    return v


def random_speed(cfg):
    """Náhodná rychlost z rozsahu v configu, na desetiny (např. 247.3)."""
    return f"{random.uniform(cfg['speed_min'], cfg['speed_max']):.1f}"


def grab_screen():
    with MSS() as sct:
        shot = sct.grab(sct.monitors[1])
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def select_region(root):
    root.withdraw()
    root.update()
    time.sleep(0.4)
    img = grab_screen()

    top = tk.Toplevel(root)
    top.attributes("-fullscreen", True)
    top.attributes("-topmost", True)
    top.configure(cursor="crosshair")
    top.update_idletasks()
    sw, sh = top.winfo_screenwidth(), top.winfo_screenheight()

    canvas = tk.Canvas(top, width=sw, height=sh, highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    top.photo = ImageTk.PhotoImage(img.resize((sw, sh)))
    canvas.create_image(0, 0, anchor="nw", image=top.photo)
    canvas.create_text(
        sw // 2, 30, fill="red", font=("Arial", 18, "bold"),
        text="Tažením myši označ oblast s textem (ESC = zrušit)",
    )

    st = {"x0": 0, "y0": 0, "rect": None, "box": None}

    def press_(e):
        st["x0"], st["y0"] = e.x, e.y
        st["rect"] = canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="red", width=2)

    def drag(e):
        if st["rect"]:
            canvas.coords(st["rect"], st["x0"], st["y0"], e.x, e.y)

    def release(e):
        st["box"] = (min(st["x0"], e.x), min(st["y0"], e.y),
                     max(st["x0"], e.x), max(st["y0"], e.y))
        top.destroy()

    canvas.bind("<ButtonPress-1>", press_)
    canvas.bind("<B1-Motion>", drag)
    canvas.bind("<ButtonRelease-1>", release)
    top.bind("<Escape>", lambda e: top.destroy())
    top.focus_force()
    root.wait_window(top)
    root.deiconify()

    box = st["box"]
    if not box or box[2] - box[0] < 10 or box[3] - box[1] < 10:
        return None
    sx, sy = img.width / sw, img.height / sh
    return img.crop((int(box[0] * sx), int(box[1] * sy),
                     int(box[2] * sx), int(box[3] * sy)))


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
# tmavý motiv podle webu: pozadí #111213, text #EDEEF1 / #ADB1B9, akcent #76BAFE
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
    """Ozubené kolo, kreslené ve 4násobném rozlišení kvůli hladkým hranám."""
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


# ---------------------------------------------------------------- pomocné widgety
# Barvy se čtou až při volání, takže po přepnutí motivu stačí widgety postavit znovu.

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
    cfg = load_config()
    apply_theme(cfg["theme"])
    ctk.set_appearance_mode(cfg["theme"])

    root = ctk.CTk(fg_color=BG)
    root.title("Klávesník")
    root.geometry("780x780")
    root.minsize(700, 720)

    W = SimpleNamespace()  # aktuální widgety hlavního okna (po změně motivu se staví znovu)

    append_var = tk.BooleanVar(value=False)
    natural_var = tk.BooleanVar(value=True)
    mode_var = tk.StringVar(value="cpm")
    dur_var = tk.StringVar(value="60")
    cpm_var = tk.StringVar(value=random_speed(cfg))
    err_var = tk.StringVar(value=str(random.randint(cfg["errors_min"], cfg["errors_max"])))
    cnt_var = tk.StringVar(value="5")
    status = tk.StringVar(value="Připraveno.")

    ocr_state = {"pending": 0, "t0": time.time(), "anim": False}
    OCR_LABEL = "Načíst z obrazovky (OCR)"

    # stav aktualizací: idle = nic se nenabízí, available = nabízí se nová verze,
    # downloading = stahuje se
    upd = {"manifest": None, "state": "idle", "error": "", "cancel": threading.Event()}
    restart = {"go": False}

    # ztmavení hlavního okna, dokud je otevřené jiné okno aplikace: obsah okna se vyfotí,
    # ztmaví a položí se přes něj jako obrázek (samostatné okno by Windows schovalo pod dialog)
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
        except Exception:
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

    # ------------------------------------------------------------ hlavní okno

    def build_ui():
        old_text = W.box.get("1.0", "end-1c") if getattr(W, "box", None) else ""
        for child in root.winfo_children():
            child.destroy()
        root.configure(fg_color=BG)
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=0)
        root.grid_rowconfigure(2, weight=1)

        # pruh s nabídkou aktualizace (řádek 0), obsah se kreslí v render_banner()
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
        head.grid(row=1, column=0, sticky="ew", padx=32, pady=(18, 10))
        logo = ctk.CTkFrame(head, fg_color="transparent")
        logo.pack(anchor="w")
        W.arrow = ctk.CTkImage(light_image=draw_arrow(), size=(30, 30))
        ctk.CTkLabel(logo, text="", image=W.arrow).pack(side="left", padx=(0, 10))
        ctk.CTkLabel(logo, text="Klávesník", font=F(28, "bold"), text_color=TEXT).pack(side="left")
        ctk.CTkLabel(logo, text=".", font=F(28, "bold"), text_color=ACCENT).pack(side="left")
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
                               text_color=TEXT, font=F(14), wrap="word", height=300,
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
        label(foot, "ESC zastaví psaní", 13, "normal", MUTED).grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        ctk.CTkLabel(root, text=VERSION, font=F(11), text_color=MUTED).place(
            relx=1.0, rely=1.0, anchor="se", x=-12, y=-6)

        set_mode(mode_var.get())
        render_banner()

    # ------------------------------------------------------------ aktualizace

    def render_banner():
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
        w_, h_ = 420, 240
        x = root.winfo_x() + max((root.winfo_width() - w_) // 2, 0)
        y = root.winfo_y() + max((root.winfo_height() - h_) // 2, 0)
        win.geometry(f"{w_}x{h_}+{x}+{y}")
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
            except OSError:
                pass
            status.set(f"Verze {m['version']} se nebude nabízet. Najdeš ji v Nastavení přes „Zkontrolovat teď“.")
        upd["state"] = "idle"
        render_banner()

    def apply_check_result(m, manual):
        """Zpracuje výsledek kontroly. Při automatické kontrole se přeskočená verze nenabízí."""
        if upd["state"] == "downloading":
            return
        if m and (manual or not updater.same_version(m["version"], cfg["skipped_version"])):
            upd["manifest"] = m
            upd["state"] = "available"
        else:
            upd["state"] = "idle"
        render_banner()

    def check_updates_bg():
        """Tichá kontrola při startu. Bez internetu nebo při chybě se nic neukáže."""
        def run():
            try:
                m = updater.check(VERSION)
            except Exception:
                return
            root.after(0, lambda: apply_check_result(m, False))

        threading.Thread(target=run, daemon=True).start()

    def update_click():
        m = upd["manifest"]
        if not m or upd["state"] != "available":
            return
        if typing["active"]:
            status.set("Právě se píše. Aktualizovat jde až po dopsání.")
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
        upd["error"] = ""
        upd["state"] = "downloading"
        render_banner()
        status.set(f"Stahuji {m['version']}…")

        def progress(done, total):
            if total:
                frac = min(done / total, 1.0)
                root.after(0, lambda: set_progress(frac))

        def run():
            try:
                updater.download(m, progress, upd["cancel"])
                root.after(0, update_ready)
            except updater.Cancelled:
                root.after(0, lambda: update_failed("Stahování zrušeno."))
            except updater.UpdateError as e:
                msg = f"Aktualizace se nezdařila: {e}"
                root.after(0, lambda: update_failed(msg))
            except Exception as e:
                msg = f"Aktualizace se nezdařila: {e}"
                root.after(0, lambda: update_failed(msg))

        threading.Thread(target=run, daemon=True).start()

    def set_progress(frac):
        try:
            if W.progress is not None:
                W.progress.set(frac)
                W.pct.configure(text=f"{int(frac * 100)} %")
        except tk.TclError:
            pass

    def update_failed(msg):
        upd["error"] = msg
        upd["state"] = "available"
        render_banner()
        status.set(msg)

    def update_ready():
        status.set("Restartuji aplikaci…")
        restart["go"] = True
        root.destroy()

    # ------------------------------------------------------------ nastavení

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

        w_, h_ = 540, 670
        x = root.winfo_x() + max((root.winfo_width() - w_) // 2, 0)
        y = root.winfo_y() + max((root.winfo_height() - h_) // 2, 0)
        win.geometry(f"{w_}x{h_}+{x}+{y}")

        def num(v):
            return f"{v:g}"

        sp_min = tk.StringVar(value=num(cfg["speed_min"]))
        sp_max = tk.StringVar(value=num(cfg["speed_max"]))
        er_min = tk.StringVar(value=str(cfg["errors_min"]))
        er_max = tk.StringVar(value=str(cfg["errors_max"]))
        theme_v = tk.StringVar(value=cfg["theme"])
        model_v = tk.StringVar(value=cfg["ocr_model"])
        chk_v = tk.BooleanVar(value=cfg["check_updates"])
        upd_msg = tk.StringVar(value=f"Nainstalovaná verze: {VERSION}")
        msg = tk.StringVar(value="")

        def panel(row, pady):
            p = ctk.CTkFrame(win, fg_color=SURFACE, border_color=BORDER, border_width=1, corner_radius=16)
            p.grid(row=row, column=0, sticky="ew", padx=28, pady=pady)
            p.grid_columnconfigure(0, weight=1)
            return p

        ctk.CTkLabel(win, text="Nastavení", font=F(24, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=0, sticky="w", padx=30, pady=(14, 8))

        # hodnoty při spuštění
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

        # vzhled
        p2 = panel(2, (0, 8))
        label(p2, "Vzhled", 15, "bold", TEXT).grid(row=0, column=0, sticky="w", padx=24, pady=(12, 6))
        trow = ctk.CTkFrame(p2, fg_color="transparent")
        trow.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 12))
        trow.grid_columnconfigure(0, weight=1)
        label(trow, "Barevný motiv", 14, "normal", TEXT).grid(row=0, column=0, sticky="w")
        theme_seg = segmented(trow, (("light", "Světlý"), ("dark", "Tmavý")), theme_v, 100)
        theme_seg.grid(row=0, column=1, sticky="e")

        # aktualizace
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
                except Exception:
                    m, err = None, "Kontrola selhala. Zkontroluj připojení k internetu."

                def finish():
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

        # pokročilé
        label(win, "Pokročilé nastavení", 12, "bold", MUTED).grid(
            row=4, column=0, sticky="w", padx=32, pady=(0, 4))
        p3 = panel(5, (0, 0))
        mrow = ctk.CTkFrame(p3, fg_color="transparent")
        mrow.grid(row=0, column=0, sticky="ew", padx=24, pady=12)
        mrow.grid_columnconfigure(0, weight=1)
        label(mrow, "OCR model", 14, "normal", TEXT).grid(row=0, column=0, sticky="w")
        model_seg = segmented(mrow, tuple((m, m) for m in OCR_MODELS), model_v, 84)
        model_seg.grid(row=0, column=1, sticky="e")

        ctk.CTkLabel(win, textvariable=msg, font=F(13), text_color=ERR, anchor="w",
                     justify="left", wraplength=470).grid(row=6, column=0, sticky="ew", padx=32, pady=(4, 0))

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
            if s1 > s2 or e1 > e2:
                return None, "Hodnota „od“ nesmí být větší než „do“."
            return {"speed_min": _tidy(s1), "speed_max": _tidy(s2), "errors_min": e1, "errors_max": e2,
                    "theme": theme_v.get(), "ocr_model": model_v.get(),
                    "check_updates": bool(chk_v.get())}, ""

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
                return
            theme_changed = new["theme"] != cfg["theme"]
            model_changed = new["ocr_model"] != cfg["ocr_model"]
            cfg.update(new)
            close()
            if theme_changed:
                apply_theme(cfg["theme"])
                ctk.set_appearance_mode(cfg["theme"])
                build_ui()
            if model_changed:
                start_ocr_load(cfg["ocr_model"])
            else:
                status.set("Nastavení uloženo. Rozsahy se použijí při příštím spuštění.")

        def reset():
            d = DEFAULT_CONFIG
            sp_min.set(num(d["speed_min"]))
            sp_max.set(num(d["speed_max"]))
            er_min.set(str(d["errors_min"]))
            er_max.set(str(d["errors_max"]))
            theme_seg.pick(d["theme"])
            model_seg.pick(d["ocr_model"])
            chk_v.set(d["check_updates"])
            msg.set("")

        bar = ctk.CTkFrame(win, fg_color="transparent")
        bar.grid(row=7, column=0, sticky="ew", padx=28, pady=(8, 14))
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

    # ------------------------------------------------------------ psaní a OCR

    typing = {"active": False}

    def set_status(s):
        root.after(0, lambda: status.set(s))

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
        status.set(f"Načteno {len(txt)} znaků. Zkontroluj text a dej Start.")
        W.ocr_btn.configure(state="normal")

    def ocr_error(msg):
        status.set(msg)
        W.ocr_btn.configure(state="normal")

    def ocr_thread(img):
        try:
            txt = ocr.read_text(img)
            if not txt:
                root.after(0, lambda: ocr_error("Nic se nepodařilo přečíst - zkus označit větší oblast."))
            else:
                root.after(0, lambda: insert_text(txt))
        except Exception as e:
            msg = f"Chyba OCR: {e}"
            root.after(0, lambda: ocr_error(msg))

    def do_ocr():
        W.ocr_btn.configure(state="disabled")
        img = select_region(root)
        if img is None:
            status.set("Výběr zrušen.")
            W.ocr_btn.configure(state="normal")
            return
        status.set("Čtu text…")
        threading.Thread(target=ocr_thread, args=(img,), daemon=True).start()

    def animate_loading():
        if ocr_state["pending"]:
            cur = status.get()
            if cur.startswith(("Načítám OCR", "Připraveno")):
                sec = int(time.time() - ocr_state["t0"])
                dots = "." * (1 + sec % 3)
                status.set(f"Načítám OCR{dots} ({sec} s) - psaní už můžeš používat.")
            root.after(500, animate_loading)
        else:
            ocr_state["anim"] = False

    def ocr_loaded(err):
        ocr_state["pending"] -= 1
        if ocr_state["pending"]:
            return
        W.ocr_btn.configure(state="normal", text=OCR_LABEL)
        if err:
            status.set(err)
        elif status.get().startswith("Načítám OCR"):
            status.set(f"OCR je připravené (model {ocr.used_model}).")

    def start_ocr_load(model):
        """Načte OCR s daným modelem na pozadí (při startu i po změně v nastavení)."""
        if not ocr_state["pending"]:
            ocr_state["t0"] = time.time()
        ocr_state["pending"] += 1
        W.ocr_btn.configure(state="disabled", text="OCR se načítá…")
        status.set("Načítám OCR… - psaní už můžeš používat.")
        if not ocr_state["anim"]:
            ocr_state["anim"] = True
            animate_loading()

        def run():
            err = None
            try:
                ocr.load(model)
                if ocr.used_model != model:
                    err = f"OCR model {model} se nepodařilo načíst, používá se {ocr.used_model}."
            except ImportError:
                err = "OCR není nainstalované (pip install rapidocr onnxruntime)."
            except Exception as e:
                err = f"OCR se nepodařilo načíst: {e}"
            root.after(0, lambda: ocr_loaded(err))

        threading.Thread(target=run, daemon=True).start()

    def start():
        if upd["state"] == "downloading":
            status.set("Stahuje se aktualizace, počkej na dokončení.")
            return
        text = W.box.get("1.0", "end-1c")
        if not text.strip():
            status.set("Nejdřív vlož nebo načti nějaký text.")
            return
        try:
            mode = mode_var.get()
            value = parse_number(cpm_var.get() if mode == "cpm" else dur_var.get())
            mistakes = int(err_var.get())
            countdown = int(cnt_var.get())
            if value <= 0 or mistakes < 0 or countdown < 0:
                raise ValueError
        except ValueError:
            status.set("Zkontroluj čísla v nastavení.")
            return
        stop_flag.clear()
        typing["active"] = True
        W.start_btn.configure(state="disabled", text="Píše se…", fg_color=BORDER_STRONG)
        threading.Thread(
            target=worker,
            args=(text, mode, value, mistakes, countdown, natural_var.get(), set_status, done),
            daemon=True,
        ).start()

    build_ui()
    start_ocr_load(cfg["ocr_model"])

    res = updater.take_result()
    if res:
        if res.get("ok"):
            status.set(f"Aplikace byla aktualizována na {res.get('version') or VERSION}.")
        else:
            status.set("Aktualizace se nezdařila, vrácena původní verze"
                       + (f" ({res['error']})." if res.get("error") else "."))
    if cfg["check_updates"]:
        check_updates_bg()

    root.mainloop()

    if restart["go"]:
        if os.environ.get("KLAVESNIK_LAUNCHER"):
            # výměnu souborů udělá start.bat (apply_update.py) a spustí aplikaci znovu
            sys.exit(updater.EXIT_CODE)
        # spuštěno přímo přes gui.py: výměna se udělá tady a aplikace se spustí znovu
        apply_update.apply()
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())],
                         cwd=str(Path(__file__).resolve().parent))


if __name__ == "__main__":
    main()
