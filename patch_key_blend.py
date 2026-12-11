"""Blend beat + vocal evidence for key choice in the adaptive tuner (no knobs).
Usage: python patch_key_blend.py [base_dir]   (default ~/WrattyGstudio2)
Backs up both files (.bak-keyblend), aborts without writing if any anchor is missing, and restores on compile failure."""
import os, sys, shutil, py_compile

base = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "~/WrattyGstudio2")
eng_p = os.path.join(base, "vocaltune", "engine.py")
mod_p = os.path.join(base, "modal_tune.py")

JOINT = '''def _joint_key(theory, chromas):
    """Score all 24 keys against every source (beat chroma, vocal pitch classes). Each source is weighted
    by how concentrated (non-flat) it is, so a key has to fit both to win and a flat source barely votes."""
    profs = (("major", theory.KK_MAJOR), ("minor", theory.KK_MINOR))
    ws, ps = [], []
    for c in chromas:
        p = np.clip(np.nan_to_num(np.asarray(c, dtype=float)), 0.0, None)
        s = p.sum()
        if s <= 1e-12:
            continue
        p = p / s
        ent = -float(np.sum(p * np.log(p + 1e-12)))
        ws.append(max(1e-3, 1.0 - ent / np.log(12.0))); ps.append(p)
    if not ps:
        return theory.detect_key(np.ones(12))
    scores = []
    for k in range(12):
        for mode, prof in profs:
            r = 0.0
            for w, p in zip(ws, ps):
                cc = np.corrcoef(p, np.roll(prof, k))[0, 1]
                r += w * (0.0 if np.isnan(cc) else cc)
            scores.append((r / sum(ws), k, mode))
    scores.sort(reverse=True)
    best = scores[0]
    rel = (best[1] + (9 if best[2] == "major" else 3)) % 12
    runner = next(s for s in scores[1:] if not (s[1] == rel and s[2] != best[2]))
    return theory.KeyEstimate(best[1], best[2], float(best[0]), float(best[0] - runner[0]))


'''

KEYBLOCK = '''            ke_v = theory.detect_key(vhist)
            ke = ke_v; key_src = "vocal"
            info["key_vocal"] = ke_v.name
            if beat is not None:
                ch = theory.chroma_from_audio(dsp.to_mono(beat), beat_sr or sr, tuning_cents)
                ke_b = theory.detect_key(ch)
                info["key_beat"] = ke_b.name
                info["key_beat_score"] = ke_b.score; info["key_beat_margin"] = ke_b.margin
                ke = _joint_key(theory, [ch, vhist]); key_src = "beat+vocal"
                info["key_joint_score"] = ke.score; info["key_joint_margin"] = ke.margin
                agree = bool(np.array_equal(theory.scale_mask(ke_b.key, ke_b.mode), theory.scale_mask(ke_v.key, ke_v.mode)))
                info["key_sources_agree"] = agree
                if not agree:
                    info["key_uncertain"] = True
                    warnings.append("beat key and vocal key disagree; judged both together and held correction back by how well the vocal fits the chosen scale")
            else:
                if ke_v.margin < 0.03:
                    info["key_uncertain"] = True
                    warnings.append("key estimated from the vocal alone and is ambiguous - no beat was supplied to cross-check it")
            _vh = np.clip(np.nan_to_num(np.asarray(vhist, dtype=float)), 0.0, None)
            info["vocal_fit"] = float(_vh[theory.scale_mask(ke.key, ke.mode)].sum() / (_vh.sum() + 1e-12))
            key, mode = ke.key, ke.mode
'''

HOLD = '''        if info.get("key_uncertain"):
            st = replace(st, amount=st.amount * info.get("vocal_fit", 1.0))
'''

def once(src, needle, what):
    n = src.count(needle)
    if n != 1:
        sys.exit(f"ABORT: expected exactly 1 match for {what}, found {n}. Nothing was changed.")
    return src.index(needle)

eng = open(eng_p).read(); mod = open(mod_p).read()
if "_joint_key" in eng:
    sys.exit("engine.py already patched. Nothing changed.")

# 1) module-level helper before the class
i = once(eng, "class VocalTuner:\n", "class VocalTuner")
eng = eng[:i] + JOINT + eng[i:]

# 2) replace the key-selection block (from the vocal key line to the key/mode assignment)
s_marker = "            ke_v = theory.detect_key(vhist)\n"
e_marker = "            key, mode = ke.key, ke.mode\n"
s = once(eng, s_marker, "key block start")
e = once(eng, e_marker, "key block end") + len(e_marker)
if e <= s:
    sys.exit("ABORT: key block markers out of order. Nothing was changed.")
eng = eng[:s] + KEYBLOCK + eng[e:]

# 3) hold correction back when the key is uncertain (right after the adaptive step)
adapt_line = "            st = _adapt(st, qual, float(track.conf[v].mean()), singer_err, warnings)\n"
a = once(eng, adapt_line, "_adapt call") + len(adapt_line)
eng = eng[:a] + HOLD + eng[a:]

# 4) modal_tune.py: no manual key; report key source + warnings
once(mod, "key=manual_key", "key=manual_key")
mod = mod.replace("key=manual_key", "key=None")
notes_line = '"notes": len(notes_list)'
once(mod, notes_line, 'payload "notes" line')
mod = mod.replace(notes_line, notes_line + ',\n            "keySource": result.info.get("key_source"),\n            "keyUncertain": bool(result.info.get("key_uncertain")),\n            "warnings": list(result.warnings)')

for p in (eng_p, mod_p):
    shutil.copy2(p, p + ".bak-keyblend")
open(eng_p, "w").write(eng); open(mod_p, "w").write(mod)
try:
    py_compile.compile(eng_p, doraise=True); py_compile.compile(mod_p, doraise=True)
except Exception as ex:
    for p in (eng_p, mod_p):
        shutil.copy2(p + ".bak-keyblend", p)
    sys.exit(f"ABORT: compile failed, originals restored: {ex}")
print("OK: patched engine.py and modal_tune.py (backups: *.bak-keyblend). Not deployed.")
