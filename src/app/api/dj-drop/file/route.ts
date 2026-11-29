import { NextRequest, NextResponse } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { fxTicket } from "@/lib/fxTicket";
import { getDoneDrop, filesOrigin } from "@/lib/djDrop";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// Streams a finished drop to its owner. The file server only accepts a short-lived signed ticket,
// which is minted here on the server and never reaches the browser.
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
