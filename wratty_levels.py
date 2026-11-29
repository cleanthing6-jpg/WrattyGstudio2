#!/usr/bin/env python3
"""wratty_levels.py - wires fx-api/api/level_guard.py into auto.mix(). Run from the repo root:
    python3 wratty_levels.py --dry     # preview, writes nothing
    python3 wratty_levels.py           # apply (original kept as auto.py.bak-levels)
Switch it off any time without a redeploy of code: set the environment variable WRATTY_LEVEL_GUARD=0."""
import os, shutil, sys

DRY = "--dry" in sys.argv
AUTO = "fx-api/api/auto.py"
report = []

HELPER = '''def _level_guard_stage(beat, ro_map, sr, rep):
    """Raise a too-quiet beat / vocal to a pro level before the chain runs (never lowers anything). Never raises."""
    voc = _sum(list(ro_map.values())) if ro_map else None
    try:
        if __import__("os").environ.get("WRATTY_LEVEL_GUARD", "1") == "0":
            rep["level_guard"] = {"ok": False, "note": "switched off (WRATTY_LEVEL_GUARD=0)"}
            return beat, ro_map, voc
        try:
            import level_guard
        except ImportError:
            from . import level_guard
        sub = {"beat": beat}
        sub.update(ro_map)
        new, lg = level_guard.apply_to_groups(sub, sr, profile=str(_PRESET.get("_name") or "afrobeats"))
        rep["level_guard"] = lg
        if not lg.get("ok"):
            return beat, ro_map, voc
        moved = (float((lg.get("beat") or {}).get("gain_db", 0.0)) > 0.0
                 or float((lg.get("vocal") or {}).get("gain_db", 0.0)) > 0.0)
        if not moved:
            return beat, ro_map, voc
        beat2 = new["beat"]
        ro2 = {r: new[r] for r in ro_map}
        voc2 = _sum(list(ro2.values()))
        try:
            arr = rep.get("arrived")
            if isinstance(arr, dict) and "error" not in arr:
                rep["arrived_before_level_guard"] = {k: dict(v) for k, v in arr.items() if isinstance(v, dict)}
                if "beat" in arr:
                    arr["beat"]["rms_db"] = round(_rms_db(beat2), 1)
                    arr["beat"]["lufs"] = integrated_lufs(beat2, sr)
                for r, a in ro2.items():
                    if r in arr:
                        arr[r]["rms_db"] = round(_rms_db(a), 1)
        except Exception:
            pass
        return beat2, ro2, voc2
    except Exception as _e:
        rep["level_guard"] = {"ok": False, "error": str(_e)[:160]}
        return beat, ro_map, voc


'''

CALL = '''    # --- LEVEL GUARD: raise a too-quiet beat / vocal to a pro level (never lowers anything) ---
    if beat is not None and voc is not None:
        beat, ro_map, voc = _level_guard_stage(beat, ro_map, sr, rep)

'''


def edit(text, name, old, new, marker):
    if marker in text:
        report.append("skip   (already done): " + name)
        return text
    n = text.count(old)
    if n != 1:
        report.append("MANUAL (anchor found %d times, need 1): %s" % (n, name))
        return text
    report.append("ok     : " + name)
    return text.replace(old, new)


if not os.path.exists("fx-api/api/level_guard.py"):
    report.append("MISSING: fx-api/api/level_guard.py (paste the level_guard step first)")
if not os.path.exists(AUTO):
    report.append("MISSING: " + AUTO)
else:
    with open(AUTO, encoding="utf-8") as f:
        t = f.read()
    t = edit(t, "auto.py: add the level-guard helper",
             'def mix(groups, sr, loud="MEDIUM", reverb_level=1.0):',
             HELPER + 'def mix(groups, sr, loud="MEDIUM", reverb_level=1.0):',
             "def _level_guard_stage")
    t = edit(t, "auto.py: call it after the raw A/B copy is saved, before the chain runs",
             '    if beat is None and voc is None:\n        rep["mode"] = "sum"\n',
             CALL + '    if beat is None and voc is None:\n        rep["mode"] = "sum"\n',
             "= _level_guard_stage(beat, ro_map, sr, rep)")
    if not DRY and any(r.startswith("ok") for r in report):
        if not os.path.exists(AUTO + ".bak-levels"):
            shutil.copy2(AUTO, AUTO + ".bak-levels")
        with open(AUTO, "w", encoding="utf-8") as f:
            f.write(t)

print("\n".join(report))
if DRY:
    print("\n(dry run - nothing was written)")
