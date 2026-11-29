"""
modal_dj.py - DJ drop endpoint. Its own Modal app, so it cannot affect wratty-mix.

  POST {base}/   {"url": "https://...", "preset": "club", "intensity": 1.0, "bpm": 128,
                  "impact": true, "master": true, "loudness": -11}      -> {"jobId": "..."}
  GET  {base}/?id=JOB                                                   -> {"status": ..., "url": ..., "report": ...}
  Both need   Authorization: Bearer $FX_INTERNAL_SECRET   (same secret wratty-mix uses).

Chain (dj_drop_chain.py, unmastered, peak -3 dBFS) -> master_bus.master(). If master_bus fails or its
output fails the sanity checks, the unmastered drop is delivered instead and the reason is in the report.

  deploy:  modal deploy modal_dj.py
  test:    modal run modal_dj.py --path some_vocal.wav --preset club
"""
import os
import uuid

import modal

app = modal.App("wratty-dj")

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("libsndfile1", "ca-certificates", "ffmpeg")
    .pip_install("numpy", "scipy", "numba", "pedalboard>=0.9.25", "requests", "fastapi[standard]",
                 "soundfile", "boto3", "urllib3", "certifi")
    .add_local_dir("fx-api/api", remote_path="/root/api")
)

SECRET = modal.Secret.from_name("wratty-mix")
mixvol = modal.Volume.from_name("wratty-mixes", create_if_missing=True)
jobs = modal.Dict.from_name("wratty-dj-jobs", create_if_missing=True)

FILES = "https://wrattyg--wratty-files-web.modal.run"     # same file server modal_tune.py uses
PRESETS = ("club", "radio", "festival", "reveal", "announcer", "robo", "echo")
MAX_BYTES = 80 * 1024 * 1024
MASTER_CEIL_DB = -1.0


def _num(v, lo, hi, default):
    try:
        v = float(v)
    except Exception:
        return default
    if v != v:
        return default
    return min(max(v, lo), hi)


def _clean(o):
    import math
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if hasattr(o, "item"):
        try:
            return _clean(o.item())
        except Exception:
            return str(o)
    return o


def _decode_audio(raw):
    """soundfile first (wav/flac/ogg/mp3). Phone formats libsndfile cannot open (m4a/aac, webm, 3gp, amr) go through ffmpeg."""
    import io
    import os
    import subprocess
    import tempfile
    import soundfile as sf
    try:
        return sf.read(io.BytesIO(raw), always_2d=False)
    except Exception:
        pass
    d = tempfile.mkdtemp()
    src, dst = os.path.join(d, "in.bin"), os.path.join(d, "out.wav")
    try:
        with open(src, "wb") as f:
            f.write(raw)
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vn", "-f", "wav", "-c:a", "pcm_f32le", dst],
                           capture_output=True, timeout=120)
        if r.returncode != 0 or not os.path.exists(dst):
            raise ValueError("unsupported or corrupt audio file")
        return sf.read(dst, always_2d=False)
    finally:
        for _p in (src, dst):
            try:
                os.remove(_p)
            except OSError:
                pass


def _input_quality(x, snr_db):
    """What the UI should warn the user about BEFORE they blame the drop: noisy / clipped / too quiet recordings."""
    import numpy as np
    a = np.abs(np.asarray(x, dtype=np.float64))
    pk = float(a.max()) if a.size else 0.0
    flat = float(np.mean(a >= 0.998)) if a.size else 0.0            # share of samples at/over digital full scale; survives AAC/Opus, unlike 'flat at the peak'
    warns = []
    if snr_db is not None and snr_db < 15:
        warns.append("noisy")
    if flat > 0.0005:
        warns.append("clipped")
    if pk < 0.03:
        warns.append("too_quiet")
    return {"snr_db": None if snr_db is None else round(float(snr_db), 1), "peak_dbfs": round(float(20 * np.log10(max(pk, 1e-9))), 1),
            "flat_top_pct": round(flat * 100, 3), "warnings": warns}


def _js(o):
    import json
    return json.loads(json.dumps(o, default=str))


def _cleanup(x, sr, max_seconds):
    """Your engine's own declip + noise_clean on the raw phone take (mono). Each step is guarded and sanity-checked;
    a failure just skips that step. Returns (audio, report, noise_clean_changed_the_audio)."""
    import numpy as np
    a = np.asarray(x, dtype=np.float64)
    if a.ndim > 1:
        a = a.mean(axis=1)
    a = np.ascontiguousarray(a[: int(sr * max_seconds)])
    rep, changed = {}, False

    def rms(v):
        return float(np.sqrt(np.mean(v ** 2) + 1e-20))

    try:
        import declip
        fixed, drep = declip.declip(a, sr)
        fixed = np.asarray(fixed, dtype=np.float64)
        if fixed.shape == a.shape and np.isfinite(fixed).all() and float(np.max(np.abs(fixed))) <= 4.0:
            a = fixed
            rep["declip"] = _js(drep)
        else:
            rep["declip"] = "skipped: output failed sanity check"
    except Exception as e:
        rep["declip"] = "failed: " + str(e)[:80]
    try:
        import noise_clean
        y, nrep = noise_clean.clean(a, sr, role="lead")
        y = np.asarray(y, dtype=np.float64)
        if y.ndim == 2 and y.shape[0] == 1:
            y = y[0]
        if y.shape == a.shape and np.isfinite(y).all() and 0.1 * rms(a) <= rms(y) <= 1.5 * rms(a):
            changed = bool(np.max(np.abs(y - a)) > 1e-9)
            a = y
            rep["noise_clean"] = _js(nrep)
        else:
            rep["noise_clean"] = "skipped: output failed sanity check"
    except Exception as e:
        rep["noise_clean"] = "failed: " + str(e)[:80]
    return a, rep, changed


def render_drop(x, sr, preset="club", intensity=1.0, bpm=128.0, impact=True, do_master=True,
                loudness=-11.0, max_seconds=60, cleanup=True):
    """Pure function (no Modal): audio in -> ((N, 2) float32 @ 48 kHz, report). Master failure never raises."""
    import json
    import sys
    import numpy as np
    for _p in ("/root/api", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fx-api", "api")):
        if os.path.isdir(_p) and _p not in sys.path:
            sys.path.insert(0, _p)
    import dj_drop_chain as dj

    if preset not in dj.PRESETS:
        raise ValueError("unknown preset %r" % (preset,))
    try:                                                                  # judge the RAW take (before any cleanup) so the warning is honest
        quality = _input_quality(x, dj.analyze(dj._to_mono48(x, sr, max_seconds))["snr"])
    except Exception:
        quality = _input_quality(x, None)
    cleanup_rep, denoise = None, True
    if cleanup:
        x, cleanup_rep, _nc = _cleanup(x, sr, max_seconds)
        _nc_rep = cleanup_rep.get("noise_clean")
        _ncdb = 0.0
        if isinstance(_nc_rep, dict):
            try:
                _ncdb = float(_nc_rep.get("gap_noise_reduction_db") or 0.0)
                _ncs = _nc_rep.get("snr_db")
                if isinstance(_ncs, (int, float)):
                    quality["noise_clean_snr_db"] = round(float(_ncs), 1)
                    if _ncs < 15 and "noisy" not in quality["warnings"]:
                        quality["warnings"].append("noisy")      # noise_clean measures the take far better than the chain estimate
            except Exception:
                pass
        denoise = not (_nc and _ncdb >= 6.0)   # built-in denoiser stays on unless noise_clean really cleaned it (>= 6 dB)
    if cleanup_rep is not None:
        cleanup_rep["builtin_denoiser_on"] = bool(denoise)
    out, rep = dj.process_dj_drop(x, sr, preset=preset, intensity=intensity, bpm=bpm, impact=impact,
                                  headroom_peak_db=-3.0, max_seconds=max_seconds, denoise=denoise)
    out = np.nan_to_num(np.asarray(out, dtype=np.float32))
    report = {"preset": preset, "intensity": intensity, "bpm": bpm, "seconds": round(float(rep["seconds"]), 2),
              "chain": {k: rep[k] for k in ("input_snr_db", "gate", "mud_cut_db", "deess_db") if k in rep},
              "dj_master_used": False}
    report["input_quality"] = quality
    if cleanup_rep is not None:
        report["cleanup"] = cleanup_rep

    if do_master:
        try:
            import master_bus as mb
            y_in = np.ascontiguousarray(out.T, dtype=np.float32)            # (2, N): the layout mix.py uses
            y, mrep = mb.master(y_in, dj.SR, preset="afrobeats", ref_eq=False,
                                lufs=float(loudness), ceil=MASTER_CEIL_DB,
                                eq=0.0, mb=0.4, glue=0.5, sat=0.0, adapt_width=False, clip=1.0)
            y = np.asarray(y, dtype=np.float32)
            o = mrep.get("output", {}) or {}
            applied = (mrep.get("loudness") or {}).get("target_lufs", loudness)   # master_bus may lower the target itself
            chk = {"shape": bool(y.shape == y_in.shape),
                   "finite": bool(np.isfinite(y).all()),
                   "tp": bool(float(o.get("true_peak_dbtp", 99.0)) <= MASTER_CEIL_DB + 0.3),
                   "lufs": bool(abs(float(o.get("lufs", -99.0)) - float(applied)) <= 2.0)}
            if all(chk.values()):
                out = np.ascontiguousarray(y.T)
                report["dj_master_used"] = True
                report["dj_master"] = json.loads(json.dumps({
                    "input": mrep.get("input"), "output": o, "plr_guard": mrep.get("plr_guard"),
                    "peak_cut_guard": (mrep.get("loudness") or {}).get("peak_cut_guard")}, default=float))
            else:
                report["dj_master_rejected"] = chk
        except Exception as e:
            report["dj_master_error"] = str(e)[:200]

    out = np.clip(out, -1.0, 1.0).astype(np.float32)
    report["peak_dbfs"] = round(float(20 * np.log10(max(float(np.max(np.abs(out))), 1e-9))), 2)
    return out, report


@app.function(image=image, cpu=2.0, memory=4096, timeout=600, volumes={"/mixes": mixvol})
def drop_job(job_id, source, preset="club", intensity=1.0, bpm=128.0, impact=True, do_master=True,
             loudness=-11.0, max_seconds=60.0, cleanup=True):
    """source: an https URL, or raw audio bytes (used by `modal run` tests)."""
    import io
    import traceback
    import soundfile as sf
    try:
        jobs[job_id] = {"status": "running", "stage": "Loading audio..."}
        if isinstance(source, (bytes, bytearray)):
            raw = bytes(source)
        else:
            import requests
            r = requests.get(source, timeout=60, stream=True)
            r.raise_for_status()
            buf = bytearray()
            for chunk in r.iter_content(1 << 20):
                buf += chunk
                if len(buf) > MAX_BYTES:
                    raise ValueError("file too large")
            raw = bytes(buf)
        x, sr = _decode_audio(raw)
        jobs[job_id] = {"status": "running", "stage": "Rendering drop..."}
        out, report = render_drop(x, sr, preset, intensity, bpm, impact, do_master, loudness, max_seconds, cleanup)
        os.makedirs("/mixes/fx", exist_ok=True)
        sf.write("/mixes/fx/drop-%s.wav" % job_id, out, 48000, subtype="PCM_24", format="WAV")
        mixvol.commit()
        payload = {"status": "done", "url": "%s/f/fx/drop-%s.wav" % (FILES, job_id), "report": _clean(report)}
        jobs[job_id] = payload
        return payload
    except Exception as e:
        traceback.print_exc()
        jobs[job_id] = {"status": "error", "error": str(e)[:300]}
        raise


@app.function(image=image, secrets=[SECRET], timeout=120, scaledown_window=120)
@modal.asgi_app()
def api():
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
    web = FastAPI()
    key = os.environ.get("FX_INTERNAL_SECRET", "")

    def authed(request):
        return bool(key) and request.headers.get("authorization") == "Bearer " + key

    @web.get("/")
    async def status(request: Request):
        jid = request.query_params.get("id")
        if not jid:
            return {"ok": True}
        if not authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return jobs.get(jid) or {"status": "unknown"}

    @web.post("/")
    async def start(request: Request):
        if not authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        url = str(body.get("url") or "")
        if not url.startswith("https://"):
            return JSONResponse({"error": "url must be https"}, status_code=400)
        preset = str(body.get("preset") or "club")
        if preset not in PRESETS:
            return JSONResponse({"error": "unknown preset", "presets": list(PRESETS)}, status_code=400)
        job_id = uuid.uuid4().hex
        jobs[job_id] = {"status": "queued"}
        drop_job.spawn(job_id, url, preset,
                       _num(body.get("intensity"), 0.0, 1.5, 1.0),
                       _num(body.get("bpm"), 40.0, 220.0, 128.0),
                       bool(body.get("impact", True)),
                       bool(body.get("master", True)),
                       _num(body.get("loudness"), -20.0, -6.0, -11.0))
        return {"jobId": job_id}

    return web


@app.function(image=image, timeout=300)
def make_noisy(data, snr_db=12.0, hum=True, clip=True):
    """TEST HELPER: clean vocal -> believable phone take (room noise at snr_db, mains hum, hot-mic clipping, AAC 64k)."""
    import os
    import subprocess
    import tempfile
    import numpy as np
    from scipy.io import wavfile
    x, sr = _decode_audio(data)
    x = np.asarray(x, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = x[: int(sr * 20)]
    x = x / (np.max(np.abs(x)) + 1e-9) * 0.5
    f = np.fft.rfftfreq(len(x), 1.0 / sr)
    f[0] = 1.0
    rng = np.random.default_rng(7)
    n = np.fft.irfft(np.fft.rfft(rng.standard_normal(len(x))) / np.sqrt(f), len(x))        # pink-ish room/fan noise
    h = int(0.05 * sr)
    env = np.sqrt(np.convolve(x ** 2, np.ones(h) / h, "same"))
    speech = float(np.sqrt(np.mean(x[env > np.percentile(env, 50)] ** 2)))
    y = x + n / np.sqrt(np.mean(n ** 2)) * speech / 10 ** (snr_db / 20)
    if hum:
        t = np.arange(len(x)) / sr
        y = y + sum(np.sin(2 * np.pi * 50 * k * t) / k for k in (1, 2, 3)) * speech / 10 ** ((snr_db + 6) / 20)
    if clip:
        y = np.clip(y * 3.0, -0.98, 0.98)                                                  # shouted into the mic
    d = tempfile.mkdtemp()
    wav, m4a = os.path.join(d, "a.wav"), os.path.join(d, "a.m4a")
    wavfile.write(wav, sr, y.astype(np.float32))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-c:a", "aac", "-b:a", "64k",
                    "-ar", "44100", "-ac", "1", m4a], check=True)
    with open(m4a, "rb") as fh:
        return fh.read()


@app.local_entrypoint()
def test(path: str = "test_mix.mp3", preset: str = "club", bpm: float = 128.0, master: bool = True, cleanup: bool = True, degrade: float = 0.0):
    import json
    with open(path, "rb") as f:
        data = f.read()
    if degrade > 0:
        data = make_noisy.remote(data, snr_db=degrade)
        print("made a noisy phone-style take: ~%.0f dB SNR + hum + clipping + AAC 64k" % degrade)
    res = drop_job.remote(uuid.uuid4().hex, data, preset=preset, bpm=bpm, do_master=master, cleanup=cleanup)
    print(json.dumps(res, indent=2))
