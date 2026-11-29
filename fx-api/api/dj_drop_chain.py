"""dj_drop_chain.py - adaptive DJ drop / jingle chain. process_dj_drop(audio, sr, preset=...) -> (stereo float32 @48k, report)"""
from __future__ import annotations

import io
import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter1d, uniform_filter1d

SR = 48000

try:
    from numba import njit
except Exception:
    def njit(*a, **k):
        if a and callable(a[0]):
            return a[0]
        return lambda f: f


@njit
def _ar_follow(x, att, rel):
    y = np.empty_like(x)
    s = 0.0
    for i in range(x.shape[0]):
        v = x[i]
        c = att if v > s else rel
        s += c * (v - s)
        y[i] = s
    return y




# verb=[RT60 s, send mix, damp LPF Hz]  dly=[beat fraction, feedback, mix]
DEFAULTS = dict(low=1, air=2, drive=.35, verb=[1.2, .18, 7000], dly=[.5, .25, .15],
                chorus=0, ring=0, impact=.5, riser=0, sweep=0, tail=1.2)

PRESETS = {
    "club":    dict(low=1.5, air=3,   drive=.35, verb=[1.4, .20, 8000], dly=[.5,  .32, .22], chorus=.30, impact=.8,  tail=1.6),
    "radio":   dict(low=1,   air=2,   drive=.45, verb=[.7,  .12, 6000], dly=[.25, .15, .06], chorus=.10, impact=.35, tail=.7),
    "festival": dict(low=2,  air=3.5, drive=.40, verb=[2.6, .30, 9000], dly=[1,   .40, .20], chorus=.35, impact=1.0, riser=.9, tail=2.8),
    "reveal":  dict(low=1,   air=2.5, drive=.35, verb=[1.2, .18, 7500], dly=[.75, .30, .20], chorus=.20, impact=.6,  sweep=.55, tail=1.4),
    "announcer": dict(low=5, air=1,   drive=.50, verb=[1.0, .14, 4500], dly=[.5,  .18, .08], chorus=0,   impact=1.0, tail=1.2),
    "robo":    dict(low=1,   air=3,   drive=.50, verb=[.9,  .15, 7000], dly=[.25, .35, .22], chorus=.40, impact=.5,  ring=.4, tail=1.2),
    "echo":    dict(low=1,   air=2.5, drive=.30, verb=[1.8, .20, 7000], dly=[.75, .55, .30], chorus=.15, impact=.4,  tail=4.0),
}


def _db(v):
    return 20 * np.log10(np.maximum(v, 1e-9))


def _coef(t, sr=SR):
    return 1.0 - np.exp(-1.0 / (sr * t))


def _bq(kind, f0, gain_db=0.0, q=0.70710678, sr=SR):
    A = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * min(f0, sr * 0.49) / sr
    cw, sw = np.cos(w0), np.sin(w0)
    al = sw / (2 * q)
    if kind == "highpass":
        b = [(1 + cw) / 2, -(1 + cw), (1 + cw) / 2]; a = [1 + al, -2 * cw, 1 - al]
    elif kind == "lowpass":
        b = [(1 - cw) / 2, 1 - cw, (1 - cw) / 2]; a = [1 + al, -2 * cw, 1 - al]
    elif kind == "peaking":
        b = [1 + al * A, -2 * cw, 1 - al * A]; a = [1 + al / A, -2 * cw, 1 - al / A]
    else:
        sq = 2 * np.sqrt(A) * (sw / np.sqrt(2))
        if kind == "lowshelf":
            b = [A * ((A + 1) - (A - 1) * cw + sq), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - sq)]
            a = [(A + 1) + (A - 1) * cw + sq, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - sq]
        else:
            b = [A * ((A + 1) + (A - 1) * cw + sq), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - sq)]
            a = [(A + 1) - (A - 1) * cw + sq, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - sq]
    return [b[0] / a[0], b[1] / a[0], b[2] / a[0], 1.0, a[1] / a[0], a[2] / a[0]]


def _f(x, *rows):
    return signal.sosfilt(np.array(rows, dtype=float), x, axis=-1)


def _tv_filter(x, kind, f_a, f_b, t_a, t_b, q=0.7071, sr=SR, block=128):
    out = np.empty_like(x)
    zi = np.zeros((1, 2))
    for s in range(0, len(x), block):
        tc = (s + block / 2) / sr
        if tc <= t_a:
            fr = f_a
        elif tc >= t_b:
            fr = f_b
        else:
            fr = f_a * (f_b / f_a) ** ((tc - t_a) / (t_b - t_a))
        out[s:s + block], zi = signal.sosfilt(np.array([_bq(kind, fr, 0, q, sr)]), x[s:s + block], zi=zi)
    return out


def _comp(x, thr_db, ratio, knee_db, att, rel, sr=SR):
    det = np.max(np.abs(x), axis=0) if x.ndim > 1 else np.abs(x)
    lvl = _db(det)
    over = lvl - thr_db
    out = lvl.copy()
    k = max(knee_db, 1e-6)
    ink = np.abs(over) <= k / 2
    ab = over > k / 2
    out[ink] = lvl[ink] + (1 / ratio - 1) * (over[ink] + k / 2) ** 2 / (2 * k)
    out[ab] = lvl[ab] + (1 / ratio - 1) * over[ab]
    red = np.ascontiguousarray(lvl - out, dtype=np.float64)
    red = _ar_follow(red, _coef(att, sr), _coef(rel, sr))
    return x * 10 ** (-red / 20)


def _tanh_os(x, os=4):
    up = signal.resample_poly(x, os, 1)
    return signal.resample_poly(np.tanh(3.0 * up), 1, os)[:len(x)]


def _fit(a, n):
    return np.pad(a, (0, max(0, n - len(a))))[:n]


def _pan(x, p):
    ang = (p + 1) * np.pi / 4
    return x * np.cos(ang), x * np.sin(ang)


def _frames_rms(x, sr=SR, ms=20):
    fl = int(sr * ms / 1000)
    n = len(x) // fl
    return np.sqrt(np.mean(x[:n * fl].reshape(n, fl) ** 2, axis=1)) if n else np.array([1e-5])


def analyze(x, sr=SR):
    r = _frames_rms(x, sr)
    v = np.sort(r[r > 1e-5])
    if len(v) == 0:
        v = np.array([1e-5])
    floor = v[int(len(v) * .12)]
    sig = v[int(len(v) * .90)]
    low = np.sqrt(np.sum(_f(x, _bq("lowpass", 300)) ** 2) / (np.sum(x ** 2) + 1e-12))
    bright = np.sum(x[1:] * x[:-1] < 0) / len(x) * sr / 2
    act = r[r > sig * .25]
    return dict(floor=float(floor), sig=float(sig), snr=float(_db(sig) - _db(floor)),
                rms=float(np.sqrt(np.mean(act ** 2))) if len(act) else float(sig),
                mud=float(1.5 + 4 * np.clip((low - .5) / .4, 0, 1)),
                des=float(1.5 + 3.5 * np.clip((bright - 1200) / 1500, 0, 1)))


def _spectral_denoise(x, a, sr=SR):
    strength = float(np.clip((40 - a["snr"]) / 20, 0, 1)) * 1.6
    if strength <= 0.05:
        return x
    n, hop = 2048, 512
    _, _, Z = signal.stft(x, sr, nperseg=n, noverlap=n - hop, boundary="zeros")
    mag = np.abs(Z)
    e = mag.mean(axis=0)
    idx = np.argsort(e)[:max(5, len(e) // 10)]
    noise = mag[:, idx].mean(axis=1, keepdims=True)
    g = np.clip(1.0 - strength * noise / (mag + 1e-9), 10 ** (-12 / 20), 1.0)
    g = uniform_filter1d(g, size=3, axis=0)
    g = uniform_filter1d(g, size=3, axis=1)
    _, y = signal.istft(Z * g, sr, nperseg=n, noverlap=n - hop)
    return _fit(y, len(x))


def _two_way(g, sr):
    return _ar_follow(np.ascontiguousarray(g), _coef(.004, sr), _coef(.12, sr))


def _gate(x, a, sr=SR):
    clean = a["snr"] > 10
    thr = a["floor"] * 10 ** ((7 if clean else 5) / 20)
    ex, mn = (2.0, .0316) if clean else (1.0, .25)
    env = _ar_follow(np.ascontiguousarray(np.abs(x)), _coef(.002, sr), _coef(.04, sr))
    g = np.clip((env / thr) ** ex, mn, 1.0)
    g = maximum_filter1d(g, size=int(sr * .02))
    g = _two_way(g, sr)
    L = int(sr * .005)
    g = np.concatenate([g[L:], np.full(L, g[-1])])
    return x * g


def _deess(x, sr=SR, ratio=4.0):
    band = signal.sosfilt(signal.butter(2, [6000, 8000], "bandpass", fs=sr, output="sos"), x)
    env = _db(_ar_follow(np.ascontiguousarray(np.abs(band)), _coef(.0005, sr), _coef(.03, sr)))
    live = env[env > -70]
    if len(live) == 0:
        return x
    thr = np.percentile(live, 75)
    red = np.maximum(0, env - thr) * (1 - 1 / ratio)
    red = _ar_follow(np.ascontiguousarray(red), _coef(.001, sr), _coef(.02, sr))
    return x - band + band * 10 ** (-red / 20)


def _make_ir(size, damp, rng, sr=SR):
    n = int(sr * size * 1.1)
    t = np.arange(n) / sr
    cuts = [max(1500, damp * np.exp(-tt * 1.3)) for tt in np.linspace(0, size * 1.1, 5)]
    pts = np.linspace(0, n - 1, 5)
    ir = np.zeros((2, n))
    for c in range(2):
        noise = rng.uniform(-1, 1, n)
        layers = [signal.sosfilt(np.array([_bq("lowpass", fc, 0, .7071, sr)]), noise) for fc in cuts]
        mix = np.zeros(n)
        for k, ly in enumerate(layers):
            w = np.interp(np.arange(n), pts, np.eye(5)[k])
            mix += w * ly
        ir[c] = mix * 10 ** (-3 * t / size) * np.minimum(1, np.arange(n) / (sr * .012))
    return ir / np.sqrt(np.sum(ir ** 2) / 2)


def _reverb(bus, size, mix, damp, rng, total, sr=SR):
    ir = _make_ir(size, damp, rng, sr)
    pre = int(sr * .025)
    src = np.concatenate([np.zeros(pre), bus * mix * 1.6])
    out = []
    for c in range(2):
        w = signal.fftconvolve(src, ir[c])[:total]
        out.append(_f(_fit(w, total), _bq("highpass", 350), _bq("lowpass", damp)))
    return out[0], out[1]


def _pingpong(bus, t_s, fb, mix, total, sr=SR):
    fb = min(fb, .8)
    cur = _f(bus, _bq("highpass", 300), _bq("lowpass", 5000))
    d = max(1, int(round(t_s * sr)))
    L, R = np.zeros(total), np.zeros(total)
    n, amp = 1, 1.0
    while n * d < total and amp > 1e-3 and n < 64:
        if n > 1:
            cur = cur * fb; amp *= fb
        if n > 2:
            cur = _f(cur, _bq("lowpass", 3500))
        l, r = _pan(cur, -.7 if n % 2 else .7)
        off = n * d
        L[off:] += l[:total - off] * mix
        R[off:] += r[:total - off] * mix
        n += 1
    return L, R


def _chorus(bus, level, total, sr=SR):
    hp = _f(bus, _bq("highpass", 250))
    t = np.arange(total) / sr
    idx0 = np.arange(total)
    L, R = np.zeros(total), np.zeros(total)
    for base, rate, pan in ((.018, .4, -.8), (.027, .55, .8)):
        d = (base + .0025 * np.sin(2 * np.pi * rate * t)) * sr
        v = np.interp(idx0 - d, idx0, hp, left=0.0) * level * .5
        l, r = _pan(v, pan)
        L += l; R += r
    return L, R


def _exp_sweep(f0, f1, dur, n, sr=SR):
    t = np.arange(n) / sr
    f = f0 * (f1 / f0) ** (np.minimum(t, dur) / dur)
    return np.sin(2 * np.pi * np.cumsum(f) / sr)


def _impact(total, pre, lv, sr=SR):
    t0 = pre - .004
    i0 = int(t0 * sr)
    n = total - i0
    t = np.arange(n) / sr - .004
    ramp = np.clip((t + .004) / .004, 0, 1)
    peak = .28 * lv
    dec = peak * (.001 / peak) ** np.clip(t / 1.1, 0, 1) if peak > .001 else np.zeros(n)
    boom = _exp_sweep(120, 36, .6, n) * ramp * np.where(t < 0, 1, dec / max(peak, 1e-9)) * peak
    boom[int(1.2 * sr):] = 0
    pk2 = .05 * lv
    dec2 = np.where(t < 0, 1, (.001 / max(pk2, 1e-6)) ** np.clip(t / .12, 0, 1))
    snap = _exp_sweep(1800, 300, .08, n) * ramp * dec2 * pk2
    snap[int(.2 * sr):] = 0
    b, s = np.zeros(total), np.zeros(total)
    b[i0:] = boom; s[i0:] = snap
    return b, s


def _riser(total, pre, sr=SR):
    n = int(pre * sr)
    t = np.arange(n) / sr
    f = 180 * (1400 / 180) ** (t / pre)
    out = np.zeros(n)
    for cents in (-8, 8):
        ph = 2 * np.pi * np.cumsum(f * 2 ** (cents / 1200)) / sr
        ff = f * 2 ** (cents / 1200)
        for h in range(1, 45):
            m = ff * h < 8000
            if not m.any():
                break
            out += np.where(m, np.sin(h * ph) / h, 0)
    out = _tv_filter(out, "lowpass", 300, 6000, 0, pre, q=.8)
    gain = np.interp(t, [0, pre - .004, pre], [0, .07, 0])
    r = np.zeros(total)
    r[:n] = out * gain * (2 / np.pi) * .8
    return r


def _duck(dry, depth_db=3.5, sr=SR):
    env = _db(_ar_follow(np.ascontiguousarray(np.abs(dry)), _coef(.005, sr), _coef(.15, sr)))
    return 10 ** (-(depth_db * np.clip((env + 45) / 25, 0, 1)) / 20)


def _gated_rms_db(st, sr=SR):
    bl = int(sr * .4)
    ms = []
    for o in range(0, max(1, st.shape[1] - bl + 1), bl // 2):
        seg = st[:, o:o + bl]
        ms.append(np.mean(seg ** 2))
    ms = np.array(ms)
    a = ms[ms > 1e-7]
    if len(a) == 0:
        return -90.0
    a = a[a > a.mean() * .1]
    return float(10 * np.log10(a.mean()))


def _loud(st, sr=SR):
    try:
        import pyloudnorm as pyln
        return float(pyln.Meter(sr).integrated_loudness(st.T))
    except Exception:
        return _gated_rms_db(st, sr)




def _true_peak_db(st):
    return float(_db(np.max(np.abs(signal.resample_poly(st, 4, 1, axis=1)))))


def _deliver(st, peak_db, sr=SR):
    """No mastering here. Trims the dead tail, fades the last 50 ms, then (optionally) one static gain for headroom."""
    pk = np.max(np.abs(st), axis=0)
    idx = np.where(pk >= .001)[0]
    end = min(st.shape[1], (idx[-1] + 1 if len(idx) else 1) + int(.05 * sr))
    st = st[:, :end].copy()
    fo = min(int(.05 * sr), end)
    st[:, -fo:] *= np.linspace(1, 0, fo)
    if peak_db is not None:
        m = float(np.max(np.abs(st)))
        if m > 1e-9:
            st *= 10 ** (peak_db / 20) / m
    return st



def _to_mono48(audio, sr, max_seconds):
    x = np.asarray(audio, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != SR:
        g = np.gcd(int(sr), SR)
        x = signal.resample_poly(x, SR // g, int(sr) // g)
    return np.ascontiguousarray(x[:int(SR * max_seconds)])


def process_dj_drop(audio, sr, preset="club", intensity=1.0, bpm=128.0, impact=True,
                    target_loudness=None, headroom_peak_db=-3.0, denoise=True, dynamic_deess=True,
                    max_seconds=60, seed=7):
    """audio: (frames,) or (frames, channels). Returns (stereo (frames, 2) float32 @ 48 kHz, report dict)."""
    if preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}; choose from {list(PRESETS)}")
    p = {**DEFAULTS, **PRESETS[preset]}
    k = float(np.clip(intensity, 0, 1.5))
    rng = np.random.default_rng(seed)

    x = _to_mono48(audio, sr, max_seconds)
    if len(x) < SR // 10:
        raise ValueError("audio too short")
    a = analyze(x)

    if denoise:
        x = _spectral_denoise(x, a)
    x = _gate(x, a)
    act = _frames_rms(x)
    act = act[act > np.percentile(act, 90) * .25]
    rms = np.sqrt(np.mean(act ** 2)) if len(act) else a["rms"]
    x = x * float(np.clip(10 ** ((-18 - _db(rms)) / 20), .03, 30))

    des_static = a["des"] * (.5 if dynamic_deess else 1.0)
    y = _f(x, _bq("highpass", 80), _bq("peaking", 250, -a["mud"], 1.0), _bq("lowshelf", 120, p["low"]),
           _bq("peaking", 3200, 3.0, .9), _bq("peaking", 7000, -des_static, 2.5), _bq("highshelf", 11000, p["air"]))
    if dynamic_deess:
        y = _deess(y)
    y = _comp(y, -22, 4, 8, .004, .14)
    y = _comp(y, -10, 12, 2, .001, .06)
    drv = p["drive"] * k
    if drv > 0:
        s = _tanh_os(y * (1 + drv * 6))
        y = y + _f(s, _bq("highpass", 150), _bq("lowpass", 10000)) * .22 * min(1.5, drv * 2)

    pre = p["riser"] or .04
    pre_n = int(round(pre * SR))
    total = pre_n + len(y) + int(round(p["tail"] * SR))
    dry = np.zeros(total)
    dry[pre_n:pre_n + len(y)] = y
    if p["sweep"]:
        dry = _tv_filter(dry, "highpass", 1800, 40, pre, pre + p["sweep"])
        dry = _tv_filter(dry, "lowpass", 2500, 20000, pre, pre + p["sweep"])
    bus = dry

    L, R = bus.copy(), bus.copy()
    duck = _duck(dry)
    extras = np.zeros(total)
    snap = np.zeros(total)
    if impact and p["impact"] * k > 0:
        boom, snap = _impact(total, pre, p["impact"] * min(1.4, k))
        extras += boom + snap
    if p["riser"]:
        ris = _riser(total, pre)
        extras += ris
        snap = snap + ris
    vmix = p["verb"][1] * k
    if vmix > 0:
        rl, rr = _reverb(bus + snap, p["verb"][0], vmix, p["verb"][2], rng, total)
        L += rl * duck; R += rr * duck
    if p["dly"][2] * k > 0:
        dl, dr = _pingpong(bus, 60.0 / bpm * p["dly"][0], p["dly"][1], p["dly"][2] * k, total)
        L += dl * duck; R += dr * duck
    if p["chorus"] * k > 0:
        cl, cr = _chorus(bus, p["chorus"] * k, total)
        L += cl; R += cr
    if p["ring"] * k > 0:
        t = np.arange(total) / SR
        rm = _f(bus * np.sin(2 * np.pi * 70 * t), _bq("lowpass", 7000)) * p["ring"] * k
        L += rm; R += rm
    L += extras; R += extras

    out = _deliver(np.vstack([L, R]), headroom_peak_db)
    report = dict(preset=preset, intensity=k, bpm=bpm, seconds=out.shape[1] / SR,
                  input_snr_db=round(a["snr"], 1), gate="full" if a["snr"] > 10 else "gentle",
                  mud_cut_db=round(a["mud"], 1), deess_db=round(a["des"], 1),
                  peak_dbfs=round(float(_db(np.max(np.abs(out)))), 2),
                  loudness=round(_loud(out), 1))
    return out.T.astype(np.float32), report


def _read(src):
    try:
        import soundfile as sf
        x, sr = sf.read(src, always_2d=False)
        return x, sr
    except ImportError:
        from scipy.io import wavfile
        sr, x = wavfile.read(src)
        if x.dtype.kind in "iu":
            x = x.astype(np.float64) / np.iinfo(x.dtype).max
        return x, sr


def _write(dst, stereo, subtype="PCM_24"):
    try:
        import soundfile as sf
        sf.write(dst, stereo, SR, subtype=subtype, format="WAV")
    except ImportError:
        from scipy.io import wavfile
        wavfile.write(dst, SR, (np.clip(stereo, -1, 1) * 32767).astype(np.int16))


def process_file(in_path, out_path, **kw):
    x, sr = _read(in_path)
    out, rep = process_dj_drop(x, sr, **kw)
    _write(out_path, out)
    return rep


def process_bytes(wav_bytes, **kw):
    x, sr = _read(io.BytesIO(wav_bytes))
    out, _ = process_dj_drop(x, sr, **kw)
    buf = io.BytesIO()
    _write(buf, out)
    return buf.getvalue()
