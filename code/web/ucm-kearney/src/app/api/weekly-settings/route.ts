import { getUserMeLoader } from "@/lib/get-user-me-loader";
import { NextResponse } from "next/server";
import { getUpcomingWeeklyIrrSettings } from "@/lib/couchdb";

export async function GET(request: Request) {
  if (!(await getUserMeLoader()).ok) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const url = new URL(request.url);
  const search_date = url.searchParams.get("search_date") || url.searchParams.get("start_date") || '';
  console.log('GET ' + search_date);
  console.log(search_date);

  try {
    const schedules = await getUpcomingWeeklyIrrSettings(search_date);
    return NextResponse.json(schedules);
  } catch (error) {
    console.error("API error:", error);
    return NextResponse.json({ error: "Failed to fetch weekly settings" }, { status: 500 });
  }
}
