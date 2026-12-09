import re
import threading

import numpy as np


TOL = 0.5  # tolerance (násobek výšky řádku) ve prospěch zalomení
NEAR_EDGE = 0.04  # je-li nejdelší řádek do tohoto podílu šířky výřezu od pravé hrany výběru, okraj = konec nejdelšího řádku


def _ink_mask(img):
    """Maska pixelů textu (True = inkoust). Pozadí = nejčastější odstín, funguje i na tmavém."""
    g = np.array(img.convert("L"), dtype=np.int16)
    hist = np.bincount((g // 4).ravel(), minlength=64)
    bg = int(hist.argmax()) * 4 + 2
    diff = np.abs(g - bg)
    peak = int(diff.max())
    if peak < 24:
        return np.zeros(g.shape, dtype=bool)
    return diff > max(24, 0.35 * peak)


def _runs(cols):
    """Souvislé úseky True v 1D poli jako (začátek, konec) s půlotevřeným koncem."""
    padded = np.concatenate(([0], cols.astype(np.int8), [0]))
    d = np.diff(padded)
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()))


def _word_gap_limit(gaps, H):
    """Od jaké šířky mezery (px) jde o mezeru mezi slovy, ne mezi písmeny."""
    if len(gaps) >= 4:
        g = sorted(gaps)
        best_diff, best_cut = 0.0, None
        for a, b in zip(g, g[1:]):
            if b >= 0.12 * H and b >= 1.5 * max(a, 1) and b - a > best_diff:
                best_diff, best_cut = b - a, (a + b) / 2
        if best_cut is not None:
            return best_cut
    return 0.17 * H


def _line_geometry(mask, y0, y1, H, drop_cols):
    """Změří řádek z pixelů: levý a pravý okraj inkoustu, šířku prvního slova, mezery mezi slovy."""
    h = y1 - y0
    top = max(int(y0 + 0.2 * h), 0)
    bot = min(int(y1 - 0.2 * h) + 1, mask.shape[0])
    if bot <= top:
        top, bot = max(int(y0), 0), min(int(y1) + 1, mask.shape[0])
    if bot <= top:
        return None
    runs = _runs(mask[top:bot].any(axis=0) & ~drop_cols)
    if not runs:
        return None
    gaps = [b[0] - a[1] for a, b in zip(runs, runs[1:])]
    limit = _word_gap_limit(gaps, H)
    left, right = runs[0][0], runs[-1][1]
    first_end = right
    for i, g in enumerate(gaps):
        if g >= limit:
            first_end = runs[i][1]
            break
    return {"left": left, "right": right, "first": first_end - left,
            "gaps": [g for g in gaps if g >= limit]}


def boxes_to_text(res, img):
    """Složí text z OCR boxů. Řádek se zalomí (spojí mezerou), pokud by se první slovo
    dalšího řádku už nevešlo do pravého okraje; jinak tam byl Enter. Okraj je pravá hrana
    výběru myší, nebo konec nejdelšího řádku, je-li tomu okraji blízko (NEAR_EDGE).
    Šířky se měří z pixelů obrázku, ne z odhadu OCR modelu."""
    items = []
    for box, txt, _conf in res:
        txt = txt.strip()
        if not txt:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        items.append({"x0": min(xs), "y0": min(ys), "y1": max(ys),
                      "yc": (min(ys) + max(ys)) / 2,
                      "h": max(ys) - min(ys), "t": txt})
    if not items:
        return ""
    hs = sorted(it["h"] for it in items)
    H = max(hs[len(hs) // 2], 1)

    items.sort(key=lambda d: d["yc"])
    lines = []
    for it in items:
        if lines and abs(it["yc"] - lines[-1]["yc"]) <= 0.5 * H:
            ln = lines[-1]
            ln["items"].append(it)
            ln["yc"] = sum(x["yc"] for x in ln["items"]) / len(ln["items"])
        else:
            lines.append({"yc": it["yc"], "items": [it]})

    mask = _ink_mask(img)
    # svislé čáry přes celou výšku výběru (okraje, posuvník) nejsou text
    drop_cols = np.zeros(mask.shape[1], dtype=bool)
    if mask.shape[0] > 4 * H:
        drop_cols = mask.mean(axis=0) > 0.9
    margin = mask.shape[1]

    texts, ycs, geos = [], [], []
    for ln in lines:
        its = sorted(ln["items"], key=lambda d: d["x0"])
        s = its[0]["t"]
        for a, b in zip(its, its[1:]):
            attach = b["t"][0] in ",.;:!?)»”" or a["t"][-1] in "(«„"
            s += ("" if attach else " ") + b["t"]
        texts.append(s)
        ycs.append(ln["yc"])
        geos.append(_line_geometry(mask, min(x["y0"] for x in its),
                                   max(x["y1"] for x in its), H, drop_cols))

    # Okraj pro "vešlo by se slovo": hrana výběru myší. Pokud je nejdelší řádek blíž než
    # NEAR_EDGE šířky výřezu od této hrany, výběr byl jen mírně volný a okraj se
    # počítá od konce nejdelšího řádku.
    rights = [g["right"] for g in geos if g]
    if rights and margin - max(rights) <= NEAR_EDGE * margin:
        margin = max(rights)

    all_gaps = sorted(g for geo in geos if geo for g in geo["gaps"])
    space = all_gaps[len(all_gaps) // 2] if all_gaps else 0.25 * H
    tol = TOL * H

    out = texts[0]
    for k in range(1, len(texts)):
        if ycs[k] - ycs[k - 1] > 1.8 * H:
            out += "\n\n" + texts[k]
            continue
        a, b = geos[k - 1], geos[k]
        # při nejistotě raději zalomení, chybně spojený řádek se opravuje hůř
        enter = bool(a and b and margin - a["right"] >= b["first"] + space + tol)
        out += ("\n" if enter else " ") + texts[k]
    return out


_engine = None
_requested = None  # model, o který se naposledy žádalo
used_model = None  # model, který se opravdu načetl (může se lišit od požadovaného)
_lock = threading.Lock()


def _build(name):
    import logging
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    from rapidocr import ModelType, OCRVersion, RapidOCR
    model_type = getattr(ModelType, name)
    engine = RapidOCR(params={
        "Det.ocr_version": OCRVersion.PPOCRV6,
        "Det.model_type": model_type,
        "Rec.ocr_version": OCRVersion.PPOCRV6,
        "Rec.model_type": model_type,
        "Rec.lang_type": "cs",
        "Global.use_cls": False,
        "Det.unclip_ratio": 2.0,
        "Det.limit_type": "min",
        "Det.limit_side_len": 400,
    })
    engine(np.full((64, 256, 3), 255, dtype=np.uint8))
    return engine


def load(model=None):
    """Načte OCR engine. model = TINY / SMALL / MEDIUM. Bez parametru vrátí už načtený
    engine (nebo načte SMALL). Jiný model než aktuální se načte znovu. Když se požadovaný
    model nepodaří načíst, použije se SMALL (skutečný model je v used_model)."""
    global _engine, _requested, used_model
    with _lock:
        if model is None:
            if _engine is not None:
                return _engine
            model = "SMALL"
        wanted = str(model).upper()
        if _engine is None or _requested != wanted:
            try:
                _engine, used_model = _build(wanted), wanted
            except Exception:
                if wanted == "SMALL":
                    raise
                _engine, used_model = _build("SMALL"), "SMALL"
            _requested = wanted
        return _engine


def _read(img):
    engine = load()
    rgb = img.convert("RGB")
    res = engine(np.array(rgb), use_det=True, use_cls=False, use_rec=True)
    if res is None or res.boxes is None or res.txts is None:
        return ""
    items = [(b, t, sc) for b, t, sc in zip(res.boxes, res.txts, res.scores)
             if sc >= 0.3]
    return boxes_to_text(items, rgb)


def clean(txt):
    txt = txt.replace("\x0c", "").strip()
    return re.sub(r"[ \t]{2,}", " ", txt)


def read_text(img):
    return clean(_read(img))
