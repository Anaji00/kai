import crypto from "crypto";
import { NextRequest, NextResponse } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function resolveTrustedBackendUrl(): string {
  // Strictly resolve from trusted server env vars only (never from untrusted request Host headers)
  const configured = (
    process.env.BACKEND_API_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    process.env.NEXT_PUBLIC_SITE_URL ||
    ""
  ).trim();
  if (configured && /^https?:\/\//i.test(configured)) {
    return configured.replace(/\/$/, "");
  }
  const vercelUrl = (process.env.VERCEL_URL || "").trim();
  if (vercelUrl) {
    return `https://${vercelUrl.replace(/^https?:\/\//i, "").replace(/\/$/, "")}`;
  }
  return "http://127.0.0.1:8000";
}

function timingSafeEquals(a: string, b: string): boolean {
  const bufA = Buffer.from(a, "utf8");
  const bufB = Buffer.from(b, "utf8");
  if (bufA.length !== bufB.length) return false;
  return crypto.timingSafeEqual(bufA, bufB);
}

function isAuthorizedCron(req: NextRequest): boolean {
  const cronSecret = (process.env.CRON_SECRET || "").trim();
  const authHeader = req.headers.get("authorization") || "";
  if (cronSecret) {
    return timingSafeEquals(authHeader, `Bearer ${cronSecret}`);
  }
  // Allow local development testing only when CRON_SECRET is not set
  return process.env.NODE_ENV !== "production";
}

async function triggerMilestoneSweep(req: NextRequest) {
  if (!isAuthorizedCron(req)) {
    return NextResponse.json({ error: "Unauthorized cron invocation" }, { status: 401 });
  }

  const baseUrl = resolveTrustedBackendUrl();
  const cronSecret = (process.env.CRON_SECRET || "").trim();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (cronSecret) {
    headers["Authorization"] = `Bearer ${cronSecret}`;
  }

  try {
    const resp = await fetch(`${baseUrl}/api/v1/sidecar/crm/run-milestone-sweep`, {
      method: "POST",
      headers,
      body: JSON.stringify({ dry_run: false }),
      cache: "no-store",
    });

    const data = await resp.json().catch(() => ({ detail: resp.statusText }));
    return NextResponse.json(data, { status: resp.status });
  } catch (err) {
    return NextResponse.json(
      { error: "Failed to invoke milestone sweep backend", detail: String(err) },
      { status: 502 }
    );
  }
}

export async function GET(req: NextRequest) {
  return triggerMilestoneSweep(req);
}

export async function POST(req: NextRequest) {
  return triggerMilestoneSweep(req);
}
