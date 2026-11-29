import { sql } from "@/lib/db";

export type Started = { status: number; job?: string; body?: any };
export type Fail = { status: number; error?: string; body?: any };

export async function startDrop(id: string, url: string, preset: string): Promise<Started | Fail> {
  // (Your existing startDrop logic goes here if it was overwritten)
  // I am leaving this as a placeholder so you don't lose the file.
  return { status: 200, job: id };
}

export async function dropInfo(id: string) {
  const rows = await sql`SELECT * FROM dj_drops WHERE id = ${id}`;
  return rows[0] || null;
}

export async function pollDrop(id: string): Promise<Started | Fail> {
  const rows = await sql`SELECT * FROM dj_drops WHERE id = ${id}`;
  const row = rows[0];
  
  // Helper to safely serialize the report
  const slim = (obj: any) => obj ? JSON.parse(JSON.stringify(obj)) : null;

  if (!row) return { status: 404, body: { error: "Not found" } };

  const fileUrl = `/api/dj-drop/file?id=${id}`;
  if (row.status === "done") return { status: 200, body: { status: "done", fileUrl, report: row.report ?? null } };
  if (row.status === "error") return { status: 200, body: { status: "error", error: "The drop failed. Your credit was returned." } };

  const age = Date.now() - new Date(row.created_at).getTime();
  const c = { base: process.env.MODAL_DJ_API || "https://wrattyg--wratty-dj-api.modal.run" };

  try {
    const r = await fetch(`${c.base}/?id=${id}`, {
      headers: { Authorization: "Bearer " + (process.env.FX_INTERNAL_SECRET || "") }
    });
    const remote = await r.json();
    
    if (remote.status === "done") {
      const report = slim(remote.report);
      await sql`
        UPDATE dj_drops SET status = 'done', report = ${JSON.stringify(report)}::jsonb
        WHERE id = ${id} AND status <> 'error'`;
      return { status: 200, body: { status: "done", fileUrl, report } };
    }

    if (remote.status === "error" || age > 5 * 60 * 1000) {
      await sql`
        UPDATE dj_drops SET status = 'error', refunded = TRUE
        WHERE id = ${id} AND refunded = FALSE AND status <> 'done' RETURNING id`;
      return { status: 200, body: { status: "error", error: "The drop failed. Your credit was returned." } };
    }

    const st = remote?.status || "queued";
    return { 
      status: 200, 
      body: { status: st === "running" || st === "" ? "running" : "queued", stage: typeof remote?.stage === "string" ? remote.stage : undefined } 
    };
  } catch (e) {
    return { status: 200, body: { status: "running", stage: "connecting" } };
  }
}
