"use client";

import { useEffect, useState } from "react";
import { IrrigationTable } from "@/components/irrigation-table";
import { SetHeaderTitle } from "@/components/set-header-title";
import { Loader2Icon } from "lucide-react"
import { Button } from "@/components/ui/button";

export default function PastIrrigations() {
  const [schedules, setSchedules] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function fetchSchedules() {
      try {
        const res = await fetch("/api/schedules?statuses=VALVE_OPENED,VALVE_CLOSED,VALVE_ON_ACK,VALVE_ON_NO_ACK,VALVE_OFF_ACK,VALVE_OFF_NO_ACK");

        if (!res.ok) {
          const errorText = await res.text();
          console.error("Fetch failed. Received HTML response:", errorText);
          return;
        }

        const data = await res.json();
        setSchedules(data);
      } catch (err) {
        console.error("Failed to fetch schedules:", err);
      } finally {
        setLoading(false);
      }
    }

    fetchSchedules();
  }, []);

  return (
    <div className="px-4 lg:px-6">
      <SetHeaderTitle title="Past Irrigations" />
      {loading ? (
        <div className="text-sm text-gray-500">Loading...</div>
      ) : (
        <IrrigationTable
          data={schedules}
          sortingKey={{ id: "requested_start_time", desc: true }}
        />)}
    </div>
  );
}
