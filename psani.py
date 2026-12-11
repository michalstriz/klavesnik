import math
import random
import threading
import time

from pynput.keyboard import Controller, Key, Listener

kb = Controller()
stop_flag = threading.Event()

BS = object()

ROWS = ["qwertzuiop", "asdfghjkl", "yxcvbnm"]
ROW_OFFSET = [0.0, 0.25, 0.75]
DIAKRITIKA = set("áéíóúůýčďěňřšťžÁÉÍÓÚŮÝČĎĚŇŘŠŤŽ")


def neighbor(ch):
    low = ch.lower()
    for row in ROWS:
        if low in row:
            i = row.index(low)
            opts = []
            if i > 0:
                opts.append(row[i - 1])
            if i < len(row) - 1:
                opts.append(row[i + 1])
            if opts:
                w = random.choice(opts)
                return w.upper() if ch.isupper() else w
    return None


def key_pos(ch):
    low = ch.lower()
    for r, row in enumerate(ROWS):
        if low in row:
            return (row.index(low) + ROW_OFFSET[r], r)
    return None


def pick_error(text, i, natural, positions):
    c = text[i]
    options = []
    nb = neighbor(c)
    if nb:
        options.append(("near", 6 if natural else 1))
    if natural and c.isalpha():
        if (i + 1 < len(text) and (i + 1) not in positions
                and text[i + 1].isalpha()
                and text[i + 1].lower() != c.lower()):
            options.append(("swap", 2))
        options.append(("double", 2))
    if not options:
        return None
    kind = random.choices([o[0] for o in options], [o[1] for o in options])[0]
    if kind == "near":
        return [nb], 1, 0
    if kind == "swap":
        return [text[i + 1], c], 2, 0
    return [c, c], 1, 1


def build_plan(text, mistakes, natural=True, stats=None):
    if natural:
        candidates = [i for i, c in enumerate(text) if c.isalpha()]
    else:
        candidates = [i for i, c in enumerate(text) if neighbor(c)]
    positions = set(random.sample(candidates, min(mistakes, len(candidates))))
    plan = []
    i = 0
    while i < len(text):
        if i in positions:
            err = pick_error(text, i, natural, positions)
            if err:
                wrong, span, prefix = err
                if stats is not None:
                    kind = "swap" if span == 2 else "double" if prefix else "near"
                    stats[kind] = stats.get(kind, 0) + 1
                plan.extend(wrong)
                plan.extend([BS] * (len(wrong) - prefix))
                plan.extend(text[i + prefix:i + span])
                i += span
                continue
        plan.append(text[i])
        i += 1
    return plan


def char_weight(prev, a):
    w = 1.0
    if a in DIAKRITIKA:
        w *= 1.35
    elif a.isupper():
        w *= 1.25
    elif a.isdigit() or not (a.isalpha() or a in " \n"):
        w *= 1.25
    p1 = key_pos(prev) if prev else None
    p2 = key_pos(a)
    if p1 and p2:
        if prev.lower() == a.lower():
            w *= 0.85
        else:
            d = math.hypot(p1[0] - p2[0], p1[1] - p2[1])
            w *= min(1.35, 0.85 + 0.08 * d)
    return w


def build_delays(plan, duration, natural=True):
    weights = []
    speed = 1.0
    prev = None
    prev_bs = False
    for a in plan:
        if natural:
            speed = 1.0 + (speed * random.lognormvariate(0, 0.07) - 1.0) * 0.95
            speed = min(1.3, max(0.75, speed))
            w = random.lognormvariate(0, 0.33) * speed
        else:
            w = random.uniform(0.8, 1.2)

        if a is BS:
            w *= 0.8
            if not prev_bs:
                w += random.uniform(1.0, 2.0) if natural else random.uniform(0.6, 1.2)
            prev_bs = True
        else:
            if natural:
                w *= char_weight(prev, a)
                if prev_bs:
                    w += random.uniform(0.3, 0.8)
                if a == "\n":
                    w += random.uniform(2.0, 6.0)
                elif a == " ":
                    if prev in (".", "!", "?"):
                        w += random.uniform(2.0, 5.0)
                    elif prev in (",", ";", ":"):
                        w += random.uniform(0.8, 2.0)
                elif prev == " " and random.random() < 0.10:
                    w += random.uniform(2.0, 6.0)
            elif a in " \n.,;:!?":
                w *= 2.2
            prev_bs = False
            prev = a
        weights.append(w)
    total = sum(weights)
    return [w / total * duration for w in weights]


def press(a):
    if a is BS:
        kb.press(Key.backspace)
        kb.release(Key.backspace)
    elif a == "\n":
        kb.press(Key.enter)
        kb.release(Key.enter)
    else:
        kb.type(a)


def compute_duration(text_len, mode, value):
    if mode == "cpm":
        return text_len / value * 60.0
    return value


def worker(text, mode, value, mistakes, countdown, natural, log, done):
    n = 0
    plan = []
    try:
        for s in range(countdown, 0, -1):
            if stop_flag.is_set():
                log("WARN", "Psani", "Preruseno klavesou ESC pred zacatkem psani.")
                return
            log("DEBUG", "Psani", f"Odpocet: {s} s")
            time.sleep(1)

        stats = {}
        plan = build_plan(text, mistakes, natural, stats)
        duration = compute_duration(len(text), mode, value)
        delays = build_delays(plan, duration, natural)
        planned = sum(stats.values())
        if planned < mistakes:
            log("WARN", "Psani", f"Naplanovano jen {planned} z {mistakes} chyb "
                                 "(text nema dost vhodnych mist).")
        log("DEBUG", "Psani", f"Plan: {len(text)} znaku -> {len(plan)} uhozu, chyby {planned}/{mistakes} "
                              f"(near {stats.get('near', 0)}, swap {stats.get('swap', 0)}, "
                              f"double {stats.get('double', 0)}), cil {duration:.0f} s, "
                              f"{'prirozene' if natural else 'rovnomerne'}.")
        if delays:
            log("DEBUG", "Psani", f"Prodlevy {min(delays) * 1000:.0f}-{max(delays) * 1000:.0f} ms.")
        step = max(len(plan) // 10, 1)
        late = 0
        max_late = 0.0
        start = time.perf_counter()
        t = 0.0
        for n, (a, d) in enumerate(zip(plan, delays), 1):
            t += d
            wait = start + t - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            elif -wait > 0.02:
                late += 1
                max_late = max(max_late, -wait)
            if stop_flag.is_set():
                log("WARN", "Psani", f"Preruseno klavesou ESC po {n - 1} z {len(plan)} uhozech.")
                return
            press(a)
            if n % step == 0:
                log("DEBUG", "Psani", f"Postup {n}/{len(plan)} uhozu.")
        elapsed = time.perf_counter() - start
        cpm = len(text) / elapsed * 60 if elapsed > 0 else 0
        log("INFO", "Psani", f"Hotovo za {elapsed:.0f} s ({cpm:.0f} uhozu/min).")
        log("DEBUG", "Psani", f"Nestihano {late}x, nejvetsi zpozdeni {max_late * 1000:.0f} ms.")
    except Exception as e:
        log("ERROR", "Psani", f"Psani selhalo po {max(n - 1, 0)} z {len(plan)} uhozech.", e)
    finally:
        done()


def on_key(key):
    if key == Key.esc:
        stop_flag.set()


Listener(on_press=on_key, daemon=True).start()
