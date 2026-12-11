import re
import threading
import time

import numpy as np


DEFAULT_MAX_SIDE = 2000  # výchozí limit delší strany obrazu pro OCR (px), stejný jako ve výchozím nastavení rapidocr
TOL = 0.5  # tolerance (násobek výšky řádku) ve prospěch zalomení
NEAR_EDGE = 0.04  # je-li nejdelší řádek do tohoto podílu šířky výřezu od pravé hrany výběru, okraj = konec nejdelšího řádku


def log(level, area, msg, exc=None):
    pass


verbose = False


def set_verbose(flag):
    global verbose
    import logging
    verbose = bool(flag)
    logging.getLogger("RapidOCR").setLevel(logging.INFO if verbose else logging.ERROR)


def _ink_mask(img):
    g = np.array(img.convert("L"), dtype=np.int16)
    hist = np.bincount((g // 4).ravel(), minlength=64)
    bg = int(hist.argmax()) * 4 + 2
    diff = np.abs(g - bg)
    peak = int(diff.max())
    if peak < 24:
        log("DEBUG", "OCR", "Nizky kontrast obrazu, radky se budou spojovat bez Enteru.")
        return np.zeros(g.shape, dtype=bool)
    return diff > max(24, 0.35 * peak)


def _runs(cols):
    padded = np.concatenate(([0], cols.astype(np.int8), [0]))
    d = np.diff(padded)
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()))


def _word_gap_limit(gaps, H):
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


def boxes_to_text(res, img, stats=None):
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

    rights = [g["right"] for g in geos if g]
    if rights and margin - max(rights) <= NEAR_EDGE * margin:
        margin = max(rights)

    all_gaps = sorted(g for geo in geos if geo for g in geo["gaps"])
    space = all_gaps[len(all_gaps) // 2] if all_gaps else 0.25 * H
    tol = TOL * H

    counts = stats if stats is not None else {}
    counts["lines"] = len(texts)
    log("DEBUG", "OCR", f"Vyska radku {H:.0f} px, pravy okraj {margin} px, mezera mezi slovy {space:.0f} px.")

    out = texts[0]
    for k in range(1, len(texts)):
        if ycs[k] - ycs[k - 1] > 1.8 * H:
            out += "\n\n" + texts[k]
            counts["paragraph"] = counts.get("paragraph", 0) + 1
            continue
        a, b = geos[k - 1], geos[k]
        enter = bool(a and b and margin - a["right"] >= b["first"] + space + tol)
        out += ("\n" if enter else " ") + texts[k]
        kind = "enter" if enter else "wrap"
        counts[kind] = counts.get(kind, 0) + 1
    return out


_engine = None
_requested = None
used_model = None
_lock = threading.Lock()


def _build(name, max_side=DEFAULT_MAX_SIDE):
    import logging
    level = logging.INFO if verbose else logging.ERROR
    from rapidocr import ModelType, OCRVersion, RapidOCR
    model_type = getattr(ModelType, name)
    engine = RapidOCR(params={
        "Global.log_level": "info" if verbose else "error",
        "Global.max_side_len": int(max_side),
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
    rapid_logger = logging.getLogger("RapidOCR")
    rapid_logger.setLevel(logging.ERROR)
    try:
        engine(np.full((64, 256, 3), 255, dtype=np.uint8))
    finally:
        rapid_logger.setLevel(level)
    return engine


def load(model=None, max_side=None):
    global _engine, _requested, used_model
    with _lock:
        if model is None and max_side is None and _engine is not None:
            return _engine
        wanted = str(model).upper() if model is not None else (_requested[0] if _requested else "SMALL")
        side = int(max_side) if max_side is not None else (_requested[1] if _requested else DEFAULT_MAX_SIDE)
        if _engine is None or _requested != (wanted, side):
            t0 = time.perf_counter()
            log("DEBUG", "OCR", f"Nacitam model {wanted} (max. strana {side} px).")
            try:
                _engine, used_model = _build(wanted, side), wanted
            except Exception as e:
                if wanted == "SMALL":
                    raise
                log("WARN", "OCR", f"Model {wanted} se nepodarilo nacist, pouziva se SMALL.", e)
                _engine, used_model = _build("SMALL", side), "SMALL"
            _requested = (wanted, side)
            log("DEBUG", "OCR", f"Model {used_model} pripraven za {time.perf_counter() - t0:.1f} s.")
        return _engine


def _read(img):
    engine = load()
    rgb = img.convert("RGB")
    t0 = time.perf_counter()
    res = engine(np.array(rgb), use_det=True, use_cls=False, use_rec=True)
    dt = time.perf_counter() - t0
    if res is None or res.boxes is None or res.txts is None:
        log("DEBUG", "OCR", f"Vstup {rgb.width}x{rgb.height} px, OCR nenaslo zadny text ({dt:.2f} s).")
        return ""
    items = [(b, t, sc) for b, t, sc in zip(res.boxes, res.txts, res.scores)
             if sc >= 0.3]
    total = len(res.txts)
    log("DEBUG", "OCR", f"Vstup {rgb.width}x{rgb.height} px, boxu {total} "
                        f"({total - len(items)} zahozeno, skore pod 0,3), OCR {dt:.2f} s.")
    stats = {}
    text = boxes_to_text(items, rgb, stats)
    log("DEBUG", "OCR", f"Radky: {stats.get('lines', 0)}, zalomeni {stats.get('wrap', 0)}x, "
                        f"Enter {stats.get('enter', 0)}x, odstavec {stats.get('paragraph', 0)}x.")
    return text


def clean(txt):
    txt = txt.replace("\x0c", "").strip()
    return re.sub(r"[ \t]{2,}", " ", txt)


def read_text(img):
    return clean(_read(img))
