import { getUserMeLoader } from "@/lib/get-user-me-loader";
import { NextResponse } from "next/server";

function formatDate(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')

  const year = date.getFullYear()
  const month = pad(date.getMonth() + 1)
  const day = pad(date.getDate())
  const hours = pad(date.getHours())
  const minutes = pad(date.getMinutes())
  const seconds = pad(date.getSeconds())

  return `${year}-${month}-${day} ${hours}:${minutes}:${seconds}`
}


export async function GET(request: Request) {
  if (!(await getUserMeLoader()).ok) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });

  const now = new Date()
  const thirtyDaysAgo = new Date()
  thirtyDaysAgo.setDate(now.getDate() - 10)

  const todayStr = formatDate(now)
  const thirtyDaysAgoStr = formatDate(thirtyDaysAgo)

  try {
    const target = new URL("/soil-moisture-data", process.env.ORCHSMART_API_URL || "http://localhost:8000");
    target.searchParams.set("start_date", thirtyDaysAgoStr);
    target.searchParams.set("end_date", todayStr);
    const result = await fetch(target, { cache: "no-store", redirect: "error" });
    if (!result.ok) return NextResponse.json({ error: "Field API unavailable" }, { status: 502 });
    return NextResponse.json(await result.json());
  } catch (error) {
    console.error("API error:", error);
    return NextResponse.json({ error: "Failed to fetch moisture data settings" }, { status: 500 });
  }
}
