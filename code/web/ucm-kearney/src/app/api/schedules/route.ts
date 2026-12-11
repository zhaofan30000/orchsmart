import { NextRequest, NextResponse } from "next/server"
import { addSchedule, deleteScheduleWithFreshRev, getSchedules } from "@/lib/couchdb";
import { getUserMeLoader } from "@/lib/get-user-me-loader"

export async function GET(request: Request) {
  if (!(await getUserMeLoader()).ok) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const url = new URL(request.url);
  const statuses = url.searchParams.get("statuses")?.split(",") || [];

  try {
    const schedules = await getSchedules(statuses);
    return NextResponse.json(schedules);
  } catch (error) {
    console.error("API error:", error);
    return NextResponse.json({ error: "Failed to fetch schedules" }, { status: 500 });
  }
}

export async function POST(req: Request) {
  if (!(await getUserMeLoader()).ok) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const schedule = await req.json();
  if (!schedule || !["AI", "TRAD"].includes(schedule.valve_type)
      || !Number.isInteger(schedule.duration) || schedule.duration <= 0
      || !Number.isFinite(Date.parse(schedule.datetime))
      || (schedule.valve_type === "AI" && ![1, 3, 7, 9].includes(schedule.row_no))) {
    return NextResponse.json({ error: "Invalid irrigation request" }, { status: 400 });
  }
  
  const user = await getUserMeLoader();
  const res = await addSchedule(schedule, user)

  return res ? NextResponse.json({ success: true }) : NextResponse.json({ error: "Schedule was not saved" }, { status: 409 })
}

export async function DELETE(req: NextRequest) {
  if (!(await getUserMeLoader()).ok) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const { id, rev } = await req.json()

  if (typeof id !== "string" || typeof rev !== "string") {
    return NextResponse.json({ error: "Missing id" }, { status: 400 })
  }

  try {
    const result = await deleteScheduleWithFreshRev(id, rev)
    return NextResponse.json(result)
  } catch (err: any) {
    console.error("Delete failed:", err.message)
    return NextResponse.json({ error: err.message }, { status: 500 })
  }
}
