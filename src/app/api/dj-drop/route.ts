import { auth } from "@clerk/nextjs/server";
import { NextResponse } from "next/server";
import { startDrop, pollDrop, dropInfo } from "@/lib/djDrop";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

// POST { url, preset, intensity?, bpm?, impact?, master? } -> { jobId }   (costs 1 drop credit, refunded if the job fails)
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

// GET ?info=1 -> { presets, credits, plans }      GET ?id=JOB -> { status, fileUrl?, report?, error? }
export async function GET(req: Request) {
  const { userId } = await auth();
  if (!userId) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const sp = new URL(req.url).searchParams;
  if (sp.get("info")) return NextResponse.json(await dropInfo(userId));
  const r = await pollDrop(userId, sp.get("id") || "");
  return NextResponse.json(r.body, { status: r.status });
}
