"use client";

import { Loader2Icon } from "lucide-react"
import { useEffect, useState } from "react";
import { SetHeaderTitle } from "@/components/set-header-title";
import { Button } from "@/components/ui/button";
import { useRouter } from "next/navigation";

function timeConvert(timestring: string) {
    if (timestring == null) {return ''}
    const raw = timestring
    const [year, month, day, hour, minute, second] = raw.split("-").map(Number)
    const date = new Date(year, month - 1, day, hour, minute, second)

    return date.toLocaleString("en-US", {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: true,
    })
}

export default function IrrigationSettings() {
  const router = useRouter();
  const [currIrrigations, setCurrIrrigations] = useState<any>({});
  const [aiIrrigation, setAiIrrigation] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const backendUrl = "/api/field";
  const [isStopping, setIsStopping] = useState(false);


  useEffect(() => {
    if (!backendUrl) return;

    async function fetchCurrIrrigations() {
      try {
        const res = await fetch(`${backendUrl}/curr-irrigations`);
        const data = await res.json();
        setCurrIrrigations(data);

        if ("AI" in data && data["AI"]) {
          setAiIrrigation(data["AI"]);
        } else {
          setAiIrrigation(null);
        }

        console.log("Current AI Irrigation:", data["AI"]);
      } catch (err) {
        console.error("Failed to fetch curr irrigations", err);
      } finally {
        setLoading(false);
      }
    }

    fetchCurrIrrigations();
  }, [backendUrl]);

  return (
    <div className="flex flex-col space-y-4 py-4">
      <SetHeaderTitle title="Valve Controller" />
      <div className="m-8">
        {!loading && aiIrrigation ? (
          <div>
            <h3 className="text-lg font-semibold mb-4">
              AI Valve
            </h3>
            <div className="mb-4">
              Started at: {timeConvert(aiIrrigation.actual_start_time)}
            </div>
            <div className="mb-4">
              Status: {aiIrrigation.status}
            </div>
            {isStopping ? (
  <Button size="sm" disabled>
    <Loader2Icon className="animate-spin mr-2 h-4 w-4" />
    Please wait
  </Button>
) : (
  <Button
    className="w-fit bg-red-600 hover:bg-red-700 text-white"
    onClick={async () => {
      if (!backendUrl) return;
      setIsStopping(true);
      try {
        const res = await fetch(
          `${backendUrl}/stop-valve?request_key=${encodeURIComponent(aiIrrigation._id)}`, { method: "POST" }
        );
        const data = await res.json();
        console.log(data);
        if ("status" in data && data["status"] === "VALVE_CLOSED") {
          alert("The valve has been stopped.");
          router.push("/dashboard/past-irrigations");
        } else {
          alert("The valve couldn't be stopped.");
        }
      } catch (err: any) {
        console.error(err);
        alert("Unexpected error: " + err.message);
      } finally {
        setIsStopping(false);
      }
    }}
  >
    Stop AI Valve
  </Button>
)}

          </div>
        ) : (
          !loading && (
            <p className="text-muted-foreground">No AI irrigation running.</p>
          )
        )}
      </div>
    </div>
  );
}
