"use client";

import { useEffect, useState } from "react";
import WeekdaysSelector from "./weekdays-selector"
import { SetHeaderTitle } from "@/components/set-header-title"


export default function IrrigationSettings() {
  const [weeklySettings, setWeeklySettings] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function fetchWeeklySettings() {
      try {
        const today = new Date();
        const todayString = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
        const res = await fetch("/api/weekly-settings?start_date=" + todayString);
        const data = await res.json();
        setWeeklySettings(data);
        console.log(data)
      } catch (err) {
        console.error("Failed to fetch schedules", err);
      } finally {
        setLoading(false);
      }
    }

    fetchWeeklySettings();
  }, []);

  return (
    <div className="flex flex-col space-y-4 py-4">
      <SetHeaderTitle title="ET based Irrigation Schedule" />

      {!loading &&
        weeklySettings.map((currWeeklySettings) => {
          console.log(currWeeklySettings);
          return <div key={currWeeklySettings.start_date} className="flex items-center">
            <WeekdaysSelector  weekSettings={currWeeklySettings} />
            
          </div>
        })}
    </div>
    
  )
}