"use client";

import { Switch } from "@/components/ui/switch"
import { useEffect, useState } from "react";
import { SetHeaderTitle } from "@/components/set-header-title";

export default function IrrigationSettings() {
  const [loading, setLoading] = useState(true);
  const [mppiEnabled, setMPPIEnabled] = useState(false);
  const backendUrl = `/api/field`;

  useEffect(() => {
    async function fetchMPPIEnabled() {
      try {
        const res = await fetch(`${backendUrl}/is-mppi-enabled`);
        const data = await res.json();
        setMPPIEnabled(data['mppi_enabled']);
      } catch (err) {
        console.error("Failed to fetch MPPI enabled flag", err);
      } finally {
        setLoading(false);
      }
    }

    fetchMPPIEnabled();
  }, []);

  const handleMPPIChange = async (checked: boolean) => {
    setMPPIEnabled(checked);

    try {
      const res = await fetch(`${backendUrl}/set-mppi-enabled`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ mppi_enabled: checked }),
      });

      if (!res.ok) {
        console.error("Failed to update MPPI setting");
      } else {
        alert('Updated MPPI Settings.')
      }
    } catch (err) {
      console.error("Error updating MPPI setting", err);
    }
  };

  return (
    <div className="flex flex-col space-y-4 py-4">
      <SetHeaderTitle title="AI Irrigation Settings" />
      <div className="m-8">
        <Switch
          checked={mppiEnabled}
          onCheckedChange={handleMPPIChange}
          disabled={loading}
        />
        <span>{mppiEnabled ? " MPPI Enabled" : " MPPI Disabled"}</span>
      </div>
    </div>
  );
}
