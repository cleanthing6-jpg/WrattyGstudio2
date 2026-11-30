import { sql } from "./db";
import { consumeCredit, refundCredit, checkCredit } from "./credits";
import { DROP_PLANS } from "./pricing";

// What users see in the style dropdown. ids MUST match PRESETS in dj_drop_chain.py.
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
const STALE_MS = 15 * 60 * 1000;        // a job still running after this is treated as failed (credit returned)
const UNKNOWN_MS = 3 * 60 * 1000;       // Modal has no record of the job after this long = failed

function cfg() {
  const base = (process.env.DJ_API_URL || "https://wrattyg--wratty-dj-api.us-east.modal.run").replace(/\/+$/, "");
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
    // falls through: credit is returned below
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
    // transient network problem: keep waiting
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
    // the refund happens exactly once, however many times the client polls
    const claimed = await sql`UPDATE dj_drops SET status = 'error', refunded = TRUE
                              WHERE id = ${id} AND refunded = FALSE AND status <> 'done' RETURNING id`;
    if (claimed.length) await refundCredit(userId, "drop");
    return { status: 200, body: { status: "error", error: "The drop failed. Your credit was returned." } };
  }
  return {
    status: 200,
    // a failed status call (st === "") must not make the UI jump back from "running" to "queued"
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
