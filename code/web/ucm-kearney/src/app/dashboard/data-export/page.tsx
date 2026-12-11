"use client";

import { Loader2Icon } from "lucide-react"
import { useEffect, useState } from "react";
import { SetHeaderTitle } from "@/components/set-header-title";
import { Button } from "@/components/ui/button";
import { useRouter } from "next/navigation";

export default function IrrigationSettings() {
  const handleDownload = async () => {
    setIsFetching(true)
    try {

      await new Promise((resolve) => setTimeout(resolve, 1000));
      const response = await fetch(`/api/field/download-past-irrigations`);

      if (!response.ok) {
        alert("Download failed");
        setIsFetching(false)
        return
      }

      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "past-irrigations.csv";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
      await new Promise((resolve) => setTimeout(resolve, 500));
      setIsFetching(false)
    } catch (error) {
      console.error("Error downloading file:", error);
      setIsFetching(false)
    }
  };
  const [isFetching, setIsFetching] = useState(false);

  

  return (
    <div className="flex flex-col space-y-4 py-4">
      <SetHeaderTitle title="Data Export" />
      <div className="m-8 flex items-center gap-4">
              <span className="font-medium">Past Irrigation Data:</span>  
            {isFetching ? (
              <Button size="sm" disabled>
                <Loader2Icon className="animate-spin mr-2 h-4 w-4" />
                Please wait
              </Button>
            ) : (
              <Button
                className="w-fit bg-green-600 hover:bg-green-700 text-white"
                onClick={handleDownload}
              >
                Download CSV
              </Button>
            )}
            </div>
    </div>
  );
}
