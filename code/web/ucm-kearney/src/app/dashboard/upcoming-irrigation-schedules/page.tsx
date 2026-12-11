"use client";

import { useEffect, useState } from "react";
import { IrrigationTable } from "@/components/irrigation-table";
import { SetHeaderTitle } from "@/components/set-header-title";

export default function UpcomingIrrigationSchedules() {
  const [schedules, setSchedules] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function fetchSchedules() {
      try {
        const res = await fetch("/api/schedules?statuses=REQUESTED,SCHEDULED");
        const data = await res.json();
        setSchedules(data);
      } catch (err) {
        console.error("Failed to fetch schedules", err);
      } finally {
        setLoading(false);
      }
    }

    fetchSchedules();
  }, []);

  return (
    <div className="px-4 lg:px-6">
      <SetHeaderTitle title="Upcoming Irrigation Schedules" />
      {loading ? (
        <div className="text-sm text-gray-500">Loading...</div>
      ) : (
        <IrrigationTable
          data={schedules}
          sortingKey={{ id: "requested_start_time", desc: false }}
        />
      )}
    </div>
  );
}
