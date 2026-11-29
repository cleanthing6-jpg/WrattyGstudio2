#!/usr/bin/env python3
"""apply_djdrop_app.py - run from ~/WrattyGstudio2.
Wires DJ drops into the app: drop credits (credits.ts / pricing.ts), the drop job helper, the start/poll route,
the ticketed file route, and two quality fixes in modal_dj.py. Nothing is written unless EVERY anchor matches;
each changed file is backed up first and everything is rolled back if any write fails. Safe to re-run."""
import os, re, sys, time, shutil, py_compile

TS = time.strftime("%Y%m%d_%H%M%S")
def die(m): print("ABORT (nothing changed):", m); sys.exit(1)
for need in ("src/lib/credits.ts", "src/lib/pricing.ts", "modal_dj.py"):
    if not os.path.exists(need): die("%s not found - cd ~/WrattyGstudio2 first" % need)

def edit(path, pairs, marker):
    s = open(path).read()
    if marker in s: return None
    for old, new in pairs:
        if old.startswith("re:"):
            n = len(re.findall(old[3:], s))
            if n != 1: die("%s: anchor found %d times (need exactly 1): %s" % (path, n, old[3:70]))
            s = re.sub(old[3:], lambda m: new, s)
            continue
        if s.count(old) != 1: die("%s: anchor found %d times (need exactly 1): %s" % (path, s.count(old), old.strip()[:70]))
        s = s.replace(old, new)
    return s

CREDITS = [
 ('export type CreditType = "beat" | "cover" | "mix" | "master";',
  'export type CreditType = "beat" | "cover" | "mix" | "master" | "drop";'),
 ('await sql`ALTER TABLE users ADD COLUMN IF NOT EXISTS master_credits INT DEFAULT 0`;',
  'await sql`ALTER TABLE users ADD COLUMN IF NOT EXISTS master_credits INT DEFAULT 0`;\n'
  '  await sql`ALTER TABLE users ADD COLUMN IF NOT EXISTS drops_used INT DEFAULT 0`;\n'
  '  await sql`ALTER TABLE users ADD COLUMN IF NOT EXISTS drop_credits INT DEFAULT 0`;'),
 ('masters: Math.max(0, Number(user.master_credits ?? 0) - Number(user.masters_used ?? 0)),',
  'masters: Math.max(0, Number(user.master_credits ?? 0) - Number(user.masters_used ?? 0)),\n'
  '    drops: Math.max(0, Number(user.drop_credits ?? 0) - Number(user.drops_used ?? 0)),'),
 (': Number(user.masters_used ?? 0);',
  ': type === "drop" ? Number(user.drops_used ?? 0)\n    : Number(user.masters_used ?? 0);'),
 ('const remaining = type === "mix" ? b.mixes : type === "master" ? b.masters : 0;',
  'const remaining = type === "mix" ? b.mixes : type === "master" ? b.masters : type === "drop" ? b.drops : 0;'),
 ('WHERE id = ${userId} AND mixes_used < mix_credits RETURNING mixes_used`;',
  'WHERE id = ${userId} AND mixes_used < mix_credits RETURNING mixes_used`;\n'
  '  } else if (type === "drop") {\n'
  '    result = await sql`UPDATE users SET drops_used = drops_used + 1\n'
  '      WHERE id = ${userId} AND drops_used < drop_credits RETURNING drops_used`;'),
 ('const addMix = plan.service === "master-only" ? 0 : plan.tracks;',
  'const addMix = plan.service === "mix-master" ? plan.tracks : 0;'),
 ('const addMaster = plan.service === "master-only" ? plan.tracks : 0;',
  'const addMaster = plan.service === "master-only" ? plan.tracks : 0;\n  const addDrop = plan.service === "drop" ? plan.tracks : 0;'),
 ('master_credits = master_credits + ${addMaster},',
  'master_credits = master_credits + ${addMaster},\n        drop_credits = drop_credits + ${addDrop},'),
 ('        tier = ${tier}\n',
  '        tier = CASE WHEN ${addDrop}::int > 0 THEN tier ELSE ${tier}::text END\n'),
 ('} else if (type === "master") {',
  '} else if (type === "drop") {\n'
  '    await sql`UPDATE users SET drops_used = GREATEST(0, drops_used - 1) WHERE id = ${userId}`;\n'
  '  } else if (type === "master") {'),
]
PRICING = [
 ('export type Service = "mix-master" | "master-only";', 'export type Service = "mix-master" | "master-only" | "drop";'),
 ('export const ALL_PAID_PLANS: MasterPlan[] = [',
  '// ---- DJ drops / jingles: sold separately, never touches a user\'s mix or master balance ----\n'
  'export const DROP_PLANS: MasterPlan[] = [\n'
  '  { id: "drop-single", name: "DJ Drop",    tracks: 1, ngn: 2000, usd: 3, tagline: "1 custom DJ drop / jingle", service: "drop" },\n'
  '  { id: "drop-3",      name: "DJ Drop x3", tracks: 3, ngn: 5000, usd: 8, tagline: "3 drops: try different styles", service: "drop", popular: true },\n'
  '];\n\n'
  'export const DROP_TIER_IDS = DROP_PLANS.map((p) => p.id);\n\n'
  'export const ALL_PAID_PLANS: MasterPlan[] = ['),
 ('...MASTER_PLANS,', '...MASTER_PLANS,\n  ...DROP_PLANS,'),
]
MODAL = [
 ('x, cleanup_rep, _nc = _cleanup(x, sr, max_seconds)',
  'x, cleanup_rep, _nc = _cleanup(x, sr, max_seconds)\n'
  '        _nc_rep = cleanup_rep.get("noise_clean")\n'
  '        _ncdb = 0.0\n'
  '        if isinstance(_nc_rep, dict):\n'
  '            try:\n'
  '                _ncdb = float(_nc_rep.get("gap_noise_reduction_db") or 0.0)\n'
  '                _ncs = _nc_rep.get("snr_db")\n'
  '                if isinstance(_ncs, (int, float)):\n'
  '                    quality["noise_clean_snr_db"] = round(float(_ncs), 1)\n'
  '                    if _ncs < 15 and "noisy" not in quality["warnings"]:\n'
  '                        quality["warnings"].append("noisy")\n'
  '            except Exception:\n'
  '                pass'),
 ('re:(?m)denoise = not _nc\\b[^\\n]*$', 'denoise = not (_nc and _ncdb >= 6.0)'),
 ('out, rep = dj.process_dj_drop(',
  'if cleanup_rep is not None:\n'
  '        cleanup_rep["builtin_denoiser_on"] = bool(denoise)\n'
  '    out, rep = dj.process_dj_drop('),
]

FILES = {
 "src/lib/djDrop.ts": r'''import { sql } from "./db";
import { consumeCredit, refundCredit, checkCredit } from "./credits";
import { DROP_PLANS } from "./pricing";

export const DJ_PRESETS = [
  { id: "club",      label: "Club",      blurb: "Punchy and wide. Built for the dance floor." },
  { id: "radio",     label: "Radio",     blurb: "Tight and clean with a short tail. Station-ID style." },
  { id: "festival",  label: "Festival",  blurb: "The biggest sound: long echo, rising sweep, huge hit." },
  { id: "reveal",    label: "Reveal",    blurb: "A filter sweep that opens up into the drop." },
  { id: "announcer", label: "Announcer", blurb: "Deep, authoritative voice with a heavy impact." },
  { id: "robo",      label: "Robo",      blurb: "Robot voice with ring-mod and doubling." },
  { id: "echo",      label: "Echo",      blurb: "Long repeating echoes that ring out." },
] as const;

const PRESET_IDS: string[] = DJ_PRESETS.map((p) => p.id);
const STALE_MS = 15 * 60 * 1000;
const UNKNOWN_MS = 3 * 60 * 1000;

function cfg() {
  const base = (process.env.DJ_API_URL || "").replace(/\/+$/, "");
  const secret = process.env.FX_INTERNAL_SECRET || "";
  return base && secret ? { base, secret } : null;
}

export function filesOrigin() {
  return (process.env.FILES_BASE_URL || "https://wrattyg--wratty-files-web.modal.run").replace(/\/+$/, "");
}

let ready = false;
async function ensureSchema() {
  if (ready) return;
  await sql`CREATE TABLE IF NOT EXISTS dj_drops (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    preset TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    url TEXT,
    report JSONB,
    refunded BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
  )`;
  await sql`CREATE INDEX IF NOT EXISTS dj_drops_user_idx ON dj_drops (user_id, created_at DESC)`;
  ready = true;
}

function num(v: unknown, lo: number, hi: number, d: number) {
  if (v === undefined || v === null || v === "") return d;
  const n = Number(v);
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d;
}

export type StartInput = { url: string; preset: string; intensity?: unknown; bpm?: unknown; impact?: unknown; master?: unknown };
type Fail = { ok: false; status: number; error: string; presets?: string[] };
type Started = { ok: true; jobId: string };

export async function startDrop(userId: string, input: StartInput): Promise<Started | Fail> {
  const c = cfg();
  if (!c) return { ok: false, status: 500, error: "DJ_API_URL / FX_INTERNAL_SECRET not set" };
  const url = String(input.url || "");
  if (!url.startsWith("https://")) return { ok: false, status: 400, error: "bad url" };
  const preset = String(input.preset || "club");
  if (!PRESET_IDS.includes(preset)) return { ok: false, status: 400, error: "unknown preset", presets: PRESET_IDS };

  await ensureSchema();
  if (!(await consumeCredit(userId, "drop"))) {
    return { ok: false, status: 402, error: "No DJ drop credits left. Buy a drop pack to continue." };
  }

  let jobId = "";
  try {
    const r = await fetch(c.base + "/", {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${c.secret}` },
      body: JSON.stringify({
        url, preset,
        intensity: num(input.intensity, 0, 1.5, 1),
        bpm: num(input.bpm, 40, 220, 128),
        impact: input.impact !== false,
        master: input.master !== false,
      }),
      signal: AbortSignal.timeout(30000),
    });
    const data: any = await r.json().catch(() => ({}));
    if (r.ok && typeof data.jobId === "string" && /^[0-9a-f]{32}$/.test(data.jobId)) jobId = data.jobId;
  } catch {
    // falls through
  }
  if (!jobId) {
    await refundCredit(userId, "drop");
    return { ok: false, status: 502, error: "Could not start the drop. Your credit was returned." };
  }

  try {
    await sql`INSERT INTO dj_drops (id, user_id, preset, status) VALUES (${jobId}, ${userId}, ${preset}, 'queued')`;
  } catch {
    await refundCredit(userId, "drop");
    return { ok: false, status: 500, error: "Could not save the job. Your credit was returned." };
  }
  return { ok: true, jobId };
}

function slim(r: any) {
  const q = r?.input_quality ?? {};
  return {
    warnings: Array.isArray(q.warnings) ? q.warnings.filter((w: unknown) => typeof w === "string") : [],
    seconds: typeof r?.seconds === "number" ? r.seconds : null,
    mastered: r?.dj_master_used === true,
  };
}

export type PollResult = { status: number; body: Record<string, unknown> };

export async function pollDrop(userId: string, id: string): Promise<PollResult> {
  if (!/^[0-9a-f]{32}$/.test(id)) return { status: 400, body: { error: "bad id" } };
  const c = cfg();
  if (!c) return { status: 500, body: { error: "DJ_API_URL / FX_INTERNAL_SECRET not set" } };
  await ensureSchema();

  const rows = await sql`SELECT id, status, report, created_at FROM dj_drops WHERE id = ${id} AND user_id = ${userId}`;
  const row = rows[0];
  if (!row) return { status: 404, body: { error: "Not found" } };

  const fileUrl = `/api/dj-drop/file?id=${id}`;
  if (row.status === "done") return { status: 200, body: { status: "done", fileUrl, report: row.report ?? null } };
  if (row.status === "error") return { status: 200, body: { status: "error", error: "The drop failed. Your credit was returned." } };

  const age = Date.now() - new Date(row.created_at).getTime();
  let remote: any = null;
  try {
    const r = await fetch(`${c.base}/?id=${id}`, {
      headers: { authorization: `Bearer ${c.secret}` },
      cache: "no-store",
      signal: AbortSignal.timeout(15000),
    });
    if (r.ok) remote = await r.json().catch(() => null);
  } catch {
    // transient
  }

  const st: string = remote && typeof remote.status === "string" ? remote.status : "";
  let fileOk = false;
  if (st === "done" && typeof remote.url === "string") {
    try { fileOk = new URL(remote.url).origin === filesOrigin(); } catch { fileOk = false; }
  }
  if (fileOk) {
    const report = slim(remote.report);
    await sql`UPDATE dj_drops SET status = 'done', url = ${remote.url}, report = ${JSON.stringify(report)}::jsonb
              WHERE id = ${id} AND status <> 'error'`;
    return { status: 200, body: { status: "done", fileUrl, report } };
  }

  const failed = st === "error" || st === "done" || age > STALE_MS || (st === "unknown" && age > UNKNOWN_MS);
  if (failed) {
    const claimed = await sql`UPDATE dj_drops SET status = 'error', refunded = TRUE
                              WHERE id = ${id} AND refunded = FALSE AND status <> 'done' RETURNING id`;
    if (claimed.length) await refundCredit(userId, "drop");
    return { status: 200, body: { status: "error", error: "The drop failed. Your credit was returned." } };
  }
  return {
    status: 200,
    body: { status: st === "running" || st === "" ? "running" : "queued", stage: typeof remote?.stage === "string" ? remote.stage : undefined },
  };
}

export async function getDoneDrop(userId: string, id: string) {
  if (!/^[0-9a-f]{32}$/.test(id)) return null;
  await ensureSchema();
  const rows = await sql`SELECT url, preset FROM dj_drops WHERE id = ${id} AND user_id = ${userId} AND status = 'done'`;
  return rows[0] ? { url: String(rows[0].url), preset: String(rows[0].preset) } : null;
}

export async function dropInfo(userId: string) {
  const c = await checkCredit(userId, "drop");
  return {
    presets: DJ_PRESETS,
    credits: c.remaining,
    plans: DROP_PLANS.map((p) => ({ id: p.id, name: p.name, drops: p.tracks, ngn: p.ngn, tagline: p.tagline, popular: !!p.popular })),
  };
}
''',
 "src/app/api/dj-drop/route.ts": r'''import { auth } from "@clerk/nextjs/server";
import { NextResponse } from "next/server";
import { startDrop, pollDrop, dropInfo } from "@/lib/djDrop";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

export async function POST(req: Request) {
  const { userId } = await auth();
  if (!userId) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const body: any = await req.json().catch(() => ({}));
  const r = await startDrop(userId, {
    url: String(body?.url || ""),
    preset: String(body?.preset || "club"),
    intensity: body?.intensity,
    bpm: body?.bpm,
    impact: body?.impact,
    master: body?.master,
  });
  if (!r.ok) return NextResponse.json({ error: r.error, ...(r.presets ? { presets: r.presets } : {}) }, { status: r.status });
  return NextResponse.json({ jobId: r.jobId });
}

export async function GET(req: Request) {
  const { userId } = await auth();
  if (!userId) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const sp = new URL(req.url).searchParams;
  if (sp.get("info")) return NextResponse.json(await dropInfo(userId));
  const r = await pollDrop(userId, sp.get("id") || "");
  return NextResponse.json(r.body, { status: r.status });
}
''',
 "src/app/api/dj-drop/file/route.ts": r'''import { NextRequest, NextResponse } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { fxTicket } from "@/lib/fxTicket";
import { getDoneDrop, filesOrigin } from "@/lib/djDrop";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const { userId } = await auth();
  if (!userId) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });

  const id = req.nextUrl.searchParams.get("id") || "";
  const drop = await getDoneDrop(userId, id);
  if (!drop) return NextResponse.json({ error: "Not found" }, { status: 404 });

  let target: URL;
  try { target = new URL(drop.url); } catch { return NextResponse.json({ error: "bad url" }, { status: 502 }); }
  if (target.origin !== filesOrigin()) return NextResponse.json({ error: "host not allowed" }, { status: 400 });

  const tk = fxTicket("read");
  const up = await fetch(drop.url, {
    cache: "no-store",
    redirect: "manual",
    headers: {
      ...(req.headers.get("range") ? { Range: req.headers.get("range")! } : {}),
      ...(tk ? { "x-fx-ticket": tk } : {}),
    },
  });
  const ctype = up.headers.get("content-type") || "";
  if (!up.ok || !up.body || ctype.includes("text/html")) {
    return NextResponse.json({ error: "upstream " + up.status }, { status: 502 });
  }

  const h = new Headers();
  h.set("Content-Type", ctype || "audio/wav");
  h.set("Cache-Control", "private, no-store");
  h.set("Accept-Ranges", up.headers.get("accept-ranges") || "bytes");
  const cl = up.headers.get("content-length");
  if (cl) h.set("Content-Length", cl);
  const cr = up.headers.get("content-range");
  if (cr) h.set("Content-Range", cr);
  const name = `Wratty-DJ-Drop-${drop.preset}.wav`.replace(/[^A-Za-z0-9._-]/g, "-");
  h.set("Content-Disposition", `${req.nextUrl.searchParams.get("dl") === "1" ? "attachment" : "inline"}; filename="${name}"`);
  return new NextResponse(up.body, { status: up.status, headers: h });
}
''',
}

plan = {}
for path, pairs, marker in (("src/lib/credits.ts", CREDITS, "drop_credits"), ("src/lib/pricing.ts", PRICING, "DROP_PLANS"), ("modal_dj.py", MODAL, "builtin_denoiser_on")):
    if path == "modal_dj.py" and "def _cleanup(" not in open(path).read():
        die("modal_dj.py is missing the earlier patches (fingerprint should be 925b7a941effd526)")
    new = edit(path, pairs, marker)
    if new is not None: plan[path] = new
for path, content in FILES.items():
    if os.path.exists(path):
        cur = open(path).read()
        if cur == content: continue
        if path.endswith("dj-drop/route.ts") and "DJ_API_URL" not in cur: die("%s exists but is not the earlier DJ drop route - not overwriting" % path)
        if path.endswith("djDrop.ts") or path.endswith("file/route.ts"): die("%s already exists with different content - not overwriting" % path)
    plan[path] = content

if not plan:
    print("already installed - nothing to do"); sys.exit(0)

done = []
try:
    for path, content in plan.items():
        if os.path.exists(path): shutil.copy(path, path + ".bak." + TS); done.append((path, True))
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True); done.append((path, False))
        open(path, "w").write(content)
    if "modal_dj.py" in plan: py_compile.compile("modal_dj.py", doraise=True)
except Exception as e:
    for path, had in done:
        if had: shutil.copy(path + ".bak." + TS, path)
        elif os.path.exists(path): os.remove(path)
    die("write failed, everything rolled back: %s" % e)
for path in plan: print("  wrote", path)
print("OK. Backups end with .bak." + TS)
print("Next: npx tsc --noEmit   (type-check)  then:  modal deploy modal_dj.py")
