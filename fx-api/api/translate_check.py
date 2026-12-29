#!/usr/bin/env python3
"""translate_check.py v2"""
import sys, subprocess, numpy as np, scipy.signal as sg
SR = 48000
def load(path):
    try:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"], capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.float32).reshape(-1, 2).T.astype(np.float64)
    except Exception:
        try:
            import soundfile as sf
            x, sr = sf.read(path, always_2d=True); x = x.T
        except Exception:
            from scipy.io import wavfile
            sr, x = wavfile.read(path); x = x.T.astype(np.float64) / (np.iinfo(x.dtype).max if x.dtype.kind == "i" else 1.0)
            x = x if x.ndim == 2 else np.stack([x, x])
        if x.shape[0] == 1: x = np.vstack([x, x])
        if sr != SR: x = sg.resample_poly(x[:2], SR, sr, axis=1)
        return x[:2]
def _k(x):
    hs = sg.sosfilt(sg.tf2sos([1.53512485958697, -2.69169618940638, 1.19839281085285], [1, -1.69065929318241, 0.73248077421585]), x)
    return sg.sosfilt(sg.tf2sos([1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621]), hs)
def lufs(x):
    x = np.atleast_2d(x); z = _k(x); n = int(0.4 * SR); h = n // 4
    if z.shape[1] < n: return -70.0
    ms = np.array([(z[:, i:i + n] ** 2).mean(1).sum() for i in range(0, z.shape[1] - n, h)])
    l = -0.691 + 10 * np.log10(ms + 1e-12); g = ms[l > -70]
    if not len(g): return -70.0
    g = ms[l > -0.691 + 10 * np.log10(g.mean()) - 10]
    return float(-0.691 + 10 * np.log10(g.mean() + 1e-12))
def bp(x, lo, hi, order=4):
    return sg.sosfilt(sg.butter(order, [lo, min(hi, SR / 2 - 1)], "band", fs=SR, output="sos"), x, axis=-1)
def win_rms_db(y, w):
    n = int(w * SR); k = len(y) // n
    return 20 * np.log10(np.sqrt((y[:k * n].reshape(k, n) ** 2).mean(1)) + 1e-9)
def crest(y, w=0.4):
    n = int(w * SR); k = len(y) // n; b = y[:k * n].reshape(k, n)
    r = np.sqrt((b ** 2).mean(1)) + 1e-9; v = 20 * np.log10(np.abs(b).max(1) / r); ok = 20 * np.log10(r) > -55
    return float(np.median(v[ok]))
CENTERS = 125 * 2 ** (np.arange(0, 19) / 3.0)
def curve(w):
    f, P = sg.welch(w, SR, nperseg=16384)
    d = np.array([10 * np.log10(P[(f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))].sum() + 1e-20) for c in CENTERS])
    return d - d[(CENTERS >= 300) & (CENTERS <= 3000)].mean()
def analyze(x):
    m = x.mean(0); weak = bp(m, 120, 9000); mid = (x[0] + x[1]) / 2; side = (x[0] - x[1]) / 2
    r = {"lufs": lufs(x), "peak": 20 * np.log10(np.abs(x).max() + 1e-12)}
    r["plr"] = r["peak"] - r["lufs"]
    r["weak_kept"] = lufs(np.stack([weak, weak])) - r["lufs"]
    for nm, lo, hi in (("kick 40-120", 40, 120), ("low-mid 120-500", 120, 500), ("vocal 1-4k", 1000, 4000), ("high 6-12k", 6000, 12000)):
        r["crest " + nm] = crest(bp(m, lo, hi))
    for nm, lo, hi in (("120-500", 120, 500), ("500-2k", 500, 2000), ("2k-8k", 2000, 8000)):
        l, rr = bp(x[0], lo, hi), bp(x[1], lo, hi)
        mono = (l + rr) / 2
        r["mono loss " + nm] = float(10 * np.log10((mono ** 2).mean() / (((l ** 2).mean() + (rr ** 2).mean()) / 2 + 1e-14) + 1e-14))
    v = bp(weak, 1000, 4000)
    full_db = win_rms_db(m, 4.0); weak_db = win_rms_db(weak, 4.0); v_db = win_rms_db(v, 4.0)
    live = full_db > np.median(full_db) - 12
    kept = (weak_db - full_db); rel = (v_db - weak_db)
    r["vocal-band share (1-4k, dB)"] = float(np.median(rel[live]))
    r["vocal-band swing p10-p90 (dB)"] = float(np.percentile(rel[live], 90) - np.percentile(rel[live], 10))
    r["_t"] = {"live": live, "kept": kept, "rel": rel, "n": len(full_db)}
    r["_curve"] = curve(weak)
    return r
SCALARS = [
 ("lufs", 1.0, {"LOW": "quieter than every reference: sounds weaker at the same volume setting", "HIGH": "louder than every reference: usually means harder limiting, less punch"}),
 ("plr", 0.7, {"LOW": "more squashed than every reference: transients and punch are reduced", "HIGH": "more dynamic than every reference"}),
 ("weak_kept", 1.0, {"LOW": "loses more level on a small speaker: leans on bass the speaker cannot play", "HIGH": "keeps more level than the references"}),
 ("crest kick 40-120", 1.0, {"LOW": "kick attack flatter than the references: a weak speaker relies on the attack to hear the kick", "HIGH": "kick more spiky than references"}),
 ("crest low-mid 120-500", 1.0, {"LOW": "low-mid punch (bass body, snare weight) flatter than references", "HIGH": "low-mid more spiky than references"}),
 ("crest vocal 1-4k", 1.0, {"LOW": "vocal/mid attacks flatter than references: consonants and clarity less distinct", "HIGH": "vocal range more spiky than references"}),
 ("crest high 6-12k", 1.0, {"LOW": "hi-hats / air transients flatter than references", "HIGH": "highs more spiky than references"}),
 ("mono loss 120-500", 0.8, {"LOW": "body range loses level when L+R are summed (phase cancellation)", "HIGH": ""}),
 ("mono loss 500-2k", 0.8, {"LOW": "vocal-body range loses level in mono (wide or doubled parts cancelling)", "HIGH": ""}),
 ("mono loss 2k-8k", 0.8, {"LOW": "presence range loses level in mono (wide stereo cancelling)", "HIGH": ""}),
 ("vocal-band share (1-4k, dB)", 1.5, {"LOW": "the 1-4 kHz band (vocal) sits lower than the references inside what a weak speaker plays: vocal can feel buried", "HIGH": "1-4 kHz band hotter than the references: can sound harsh/forward on a small speaker"}),
 ("vocal-band swing p10-p90 (dB)", 2.5, {"HIGH": "vocal-band level swings more through the song than the references: some sections lose the vocal", "LOW": ""}),
]
def mmss(i, w=4.0):
    s = int(i * w); return "%d:%02d" % (s // 60, s % 60)
def main():
    if len(sys.argv) < 3: sys.exit(__doc__)
    names = [p.split("/")[-1][:28] for p in sys.argv[1:]]
    A = analyze(load(sys.argv[1])); R = [analyze(load(p)) for p in sys.argv[2:]]
    print("MIX: %s   vs %d reference(s): %s\n" % (names[0], len(R), ", ".join(names[1:])))
    print("%-32s %8s   %-17s %s" % ("test", "MIX", "REF range", "verdict"))
    finds = []
    for key, tol, mean in SCALARS:
        refs = [r[key] for r in R]; lo, hi = min(refs), max(refs); v = A[key]
        if v < lo - tol: d, gap = "LOW", lo - v
        elif v > hi + tol: d, gap = "HIGH", v - hi
        else: d, gap = "ok", 0.0
        print("%-32s %8.1f   %6.1f .. %-7.1f %s" % (key, v, lo, hi, "ok" if d == "ok" else "%s by %.1f" % (d, gap)))
        if d != "ok" and mean.get(d): finds.append((gap / tol, key, d, gap, mean[d]))
    C = np.array([r["_curve"] for r in R]); lo, hi = C.min(0), C.max(0); dev = []
    for i, c in enumerate(CENTERS):
        if A["_curve"][i] > hi[i] + 1.5: dev.append(((A["_curve"][i] - hi[i]) / 1.5, c, "HIGH", A["_curve"][i] - hi[i]))
        elif A["_curve"][i] < lo[i] - 1.5: dev.append(((lo[i] - A["_curve"][i]) / 1.5, c, "LOW", lo[i] - A["_curve"][i]))
    print("\nTONE in the weak-speaker view (what a small speaker plays), vs the references' range:")
    if not dev: print("  inside the reference range at every frequency")
    for sev, c, d, g in sorted(dev, reverse=True)[:5]:
        print("  around %5d Hz: mix is %.1f dB %s than every reference" % (c, g, "HIGHER" if d == "HIGH" else "LOWER"))
        finds.append((sev, "tone @%dHz" % c, d, g, "%s than every reference at ~%d Hz in the weak-speaker view" % ("hotter" if d == "HIGH" else "weaker", c)))
    t = A["_t"]; live = np.where(t["live"])[0]
    if len(live) > 3:
        kmed = np.median(t["kept"][live]); rmed = np.median(t["rel"][live])
        wk = sorted(live, key=lambda i: t["kept"][i])[:3]; wv = sorted(live, key=lambda i: t["rel"][i])[:3]
        print("\nSECTIONS THAT BREAK ON A WEAK SPEAKER (4 s windows):")
        print("  biggest level loss (leans on bass the speaker can't play); typical %.1f dB:" % kmed)
        for i in wk: print("    %s  loses %.1f dB" % (mmss(i), -t["kept"][i]))
        print("  vocal band most buried (1-4 kHz vs the rest); typical %.1f dB:" % rmed)
        for i in wv: print("    %s  vocal band %.1f dB (%.1f dB below typical)" % (mmss(i), t["rel"][i], rmed - t["rel"][i]))
    print("\nWHAT IS WRONG, most serious first:")
    if not finds: print("  Nothing falls outside the range of your references on these tests.\n  (These tests cannot see vocal-vs-beat balance, vocal tone or timing, or how the vocal sits - check those on stems.)")
    for sev, k, d, g, m in sorted(finds, reverse=True)[:8]:
        print("  - %s: %s by %.1f  ->  %s" % (k, d, g, m))
if __name__ == "__main__":
    main()
