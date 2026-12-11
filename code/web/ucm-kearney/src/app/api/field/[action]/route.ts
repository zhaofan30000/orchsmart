import { NextRequest, NextResponse } from "next/server";
import { getUserMeLoader } from "@/lib/get-user-me-loader";

const readActions = ["curr-irrigations", "is-mppi-enabled", "soil-moisture-data", "download-past-irrigations"];
const writeActions = ["stop-valve", "set-mppi-enabled", "run-schedule-script"];
type Context = { params: Promise<{ action: string }> };

async function proxy(request: NextRequest, context: Context) {
  if (!(await getUserMeLoader()).ok) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const { action } = await context.params;
  const allowed = request.method === "GET" ? readActions : writeActions;
  if (!allowed.includes(action)) return NextResponse.json({ error: "Unknown operation" }, { status: 404 });
  const target = new URL("/" + action, process.env.ORCHSMART_API_URL || "http://localhost:8000");
  target.search = request.nextUrl.search;
  try {
    const body = action === "set-mppi-enabled" ? await request.text() : undefined;
    const res = await fetch(target, {
      method: request.method, body, cache: "no-store", redirect: "error",
      headers: body ? { "Content-Type": "application/json" } : {},
    });
    const headers = new Headers({ "Cache-Control": "no-store" });
    for (const key of ["content-type", "content-disposition"]) {
      const value = res.headers.get(key);
      if (value) headers.set(key, value);
    }
    return new Response(res.body, { status: res.status, headers });
  } catch {
    return NextResponse.json({ error: "Field API unavailable" }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
