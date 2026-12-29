"""Adaptive vocal repair moves: each one measures first and does nothing if not needed.
Cut-off values here are tuning choices, not industry standards."""
import numpy as np
from scipy import signal as sg
from scipy.linalg import solve_toeplitz


def level_phrases(x, sr):
    """Clip gain like an engineer: even out phrases, then words, only as far as the take needs."""
    a = np.atleast_2d(np.asarray(x, np.float32))
    hop = int(0.020 * sr)
    m = sg.sosfiltfilt(sg.butter(2, [150, 5000], "band", fs=sr, output="sos"), a.mean(axis=0))
    n = len(m) // hop
    if n < 50:
        return x, {"action": "none (too short)"}
    p = (m[:n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12
    db = 10 * np.log10(p)
    live = db[db > -70]
    if len(live) < 25:
        return x, {"action": "none (silent)"}
    act = db > max(np.percentile(live, 90) - 25.0, -60.0)
    edges = np.flatnonzero(np.diff(np.r_[0, act.astype(int), 0]))
    phrases = []
    for s, e in zip(edges[::2], edges[1::2]):
        if phrases and s - phrases[-1][1] < 10:
            phrases[-1][1] = e
        else:
            phrases.append([s, e])
    phrases = [q for q in phrases if q[1] - q[0] >= 5]
    if len(phrases) < 2:
        return x, {"action": "none (one phrase)"}
    lv = np.array([10 * np.log10(p[s:e][act[s:e]].mean()) for s, e in phrases])
    mid = float(np.median(lv))
    main = lv > mid - 18.0
    spread = float(np.percentile(lv[main], 90) - np.percentile(lv[main], 10))
    strength = float(np.clip((spread - 3.0) / 8.0, 0.0, 0.8))
    if strength <= 0:
        return x, {"action": "none (already steady)", "phrase_spread_db": round(spread, 1)}
    g = np.zeros(n)
    for (s, e), level, ok in zip(phrases, lv, main):
        if not ok:
            continue
        move = np.clip(strength * (mid - level), -6.0, 5.0)
        short = 10 * np.log10(np.convolve(p[s:e], np.ones(7) / 7, "full")[3:3 + e - s] + 1e-12)
        word = np.clip(0.5 * strength * (level - short), -2.5, 2.5) * act[s:e]
        g[s:e] = move + word
    g = np.convolve(g, np.ones(5) / 5, "same")
    gain = 10 ** (np.interp(np.arange(a.shape[1]), (np.arange(n) + 0.5) * hop, g) / 20.0)
    out = (a * gain).astype(np.float32)
    if np.asarray(x).ndim == 1:
        out = out[0]
    return out, {"action": "levelled", "phrase_spread_db": round(spread, 1), "strength": round(strength, 2),
                 "up_db": round(float(g.max()), 1), "down_db": round(float(g.min()), 1)}


def repair_long_clips(original, repaired, threshold=0.998, short=16, longest=96, order=32, ctx=600):
    """Rebuild clipped runs too long for declip.py, predicting them from the audio around them."""
    src = np.atleast_2d(np.asarray(original, np.float64))
    out = np.atleast_2d(np.array(repaired, np.float32))
    done = 0
    for ch in range(src.shape[0]):
        y = src[ch]
        hit = np.abs(y) >= threshold
        edges = np.flatnonzero(np.diff(np.r_[0, hit.astype(int), 0]))
        for s, e in zip(edges[::2], edges[1::2]):
            if not short < e - s <= longest or s < ctx or e + ctx > len(y):
                continue
            seg = out[ch, s - ctx:e + ctx].astype(np.float64)
            unknown = hit[s - ctx:e + ctx]
            r = np.correlate(seg, seg, "full")[len(seg) - 1:len(seg) + order]
            r[0] *= 1.0001
            a = np.r_[1.0, -solve_toeplitz(r[:-1], r[1:])]
            A = np.zeros((len(seg) - order, len(seg)))
            for i in range(A.shape[0]):
                A[i, i:i + order + 1] = a[::-1]
            fill = np.linalg.lstsq(A[:, unknown], -A[:, ~unknown] @ seg[~unknown], rcond=None)[0]
            pos = np.flatnonzero(unknown)
            mine = (pos >= ctx) & (pos < ctx + e - s)
            sign = np.sign(y[s:e])
            floor = np.abs(y[s:e])
            out[ch, s:e] = sign * np.clip(sign * fill[mine], floor, floor * 1.41)
            done += 1
    if np.asarray(repaired).ndim == 1:
        out = out[0]
    return out, done


def low_mid_cut(x, sr):
    """Size the second cut from the vocal as it sounds NOW, after the first cut."""
    a = np.atleast_2d(np.asarray(x, np.float32)).mean(axis=0)
    f, P = sg.welch(a, sr, nperseg=8192)
    band = lambda lo, hi: 10 * np.log10(P[(f >= lo) & (f < hi)].mean() + 1e-20)
    bump = float(band(250, 420) - 0.5 * (band(150, 220) + band(600, 1000)))
    cut = float(np.clip((bump - 2.0) * 0.7, 0.0, 2.5))
    return round(cut, 2), round(bump, 1)
