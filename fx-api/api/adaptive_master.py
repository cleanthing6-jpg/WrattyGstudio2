"""Adaptive loudness: masters at the base level, then pushes each song as loud as it can go
without losing more sub, kick transient or overall dynamics than that base master."""
import numpy as np
from scipy import signal as sg
import master_bus as mb

def _crest(x, sr, lo, hi):
    """Median short-window peak/RMS in a band (dB). Falls as transients get flattened."""
    m = sg.sosfilt(sg.butter(4, [lo, hi], btype="band", fs=sr, output="sos"), x.mean(axis=0))
    n = int(sr * 0.1)
    w = m[: len(m) // n * n].reshape(-1, n)
    rms = np.sqrt((w ** 2).mean(axis=1))
    keep = rms > np.percentile(rms, 90) * 0.25
    return float(np.median(20 * np.log10(np.abs(w[keep]).max(axis=1) / (rms[keep] + 1e-12) + 1e-12)))

def _measure(x, sr):
    sub, punch = mb._low_metrics(x, sr)
    return {"sub": float(sub), "punch": float(punch), "kick": _crest(x, sr, 30, 150), "body": _crest(x, sr, 150, 8000)}

def study_input(x, sr, top):
    """Decide from the incoming song whether it may go up, and how far."""
    plr = float(mb.true_peak_db(x, sr) - mb.lufs(x, sr))
    a = np.abs(x)
    flat = (a >= 0.999 * a.max()) & (a > 0.5)
    runs = int(sum(((f[:-2] & f[1:-1] & f[2:]) & ~np.r_[False, f[:-3]]).sum() for f in flat))
    per_min = runs / max(x.shape[1] / sr / 60.0, 1e-9)
    if per_min > 20:
        allow, why = None, "input already clipped: stay"
    elif plr < 9.0:
        allow, why = None, "input already squashed (low crest): stay"
    elif plr >= 16.0:
        allow, why = min(top, -9.0), "very spiky input: push no further than -9"
    else:
        allow, why = top, "healthy crest: may go up"
    return {"plr_db": round(plr, 2), "flat_runs_per_min": round(per_min, 1), "allowed_top": allow, "decision": why}

def master_adaptive(x, sr, preset="afrobeats", base=-10.0, top=-8.0, step=0.25, tolerance=0.5, **over):
    ceil = float(over.get("ceil", -1.0))
    tried = []

    def render(t):
        o = dict(over, lufs=t, plr_floor=ceil - t, protect_low=True)
        y, rep = mb.master(x, sr, preset, **o)
        return y, rep, float(rep["output"]["lufs"]), _measure(y, sr)

    study = study_input(x, sr, top)
    y, rep, got, ref = render(base)
    top = study["allowed_top"]
    chosen, lo, hi, t = base, base, top, top
    while top is not None and top > base:
        y_t, rep_t, got_t, now = render(t)
        loss = {k: round(ref[k] - now[k], 2) for k in ref}
        ok = max(loss.values()) <= tolerance and abs(got_t - t) <= 0.3
        tried.append({"target": t, "lufs": got_t, "loss_db": loss, "ok": bool(ok)})
        if ok:
            y, rep, chosen, lo = y_t, rep_t, t, t
        else:
            hi = t
        if hi - lo <= step:
            break
        t = round((lo + hi) / 2 / step) * step
    rep["adaptive_loudness"] = {"chosen": chosen, "base": base, "passed": chosen > base, "input_study": study, "tried": tried}
    return y, rep
