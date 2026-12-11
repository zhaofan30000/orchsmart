"use client"

import MoistureChart from "./moisture-chart"
import { useEffect, useState } from "react"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { formatDate } from "@/lib/utils"

type MoistureEntry = {
  entry_ts: string
  sites_data: {
    [site_id: string]: {
      moisture_percent: number
    }
  }
}

type SiteAggregatedData = {
  [site_id: string]: { entry_ts: string; moisture_percent: number }[]
}

function aggregateBySiteId(data: MoistureEntry[]): SiteAggregatedData {
  const result: SiteAggregatedData = {}

  for (const record of data) {
    const { entry_ts, sites_data } = record
    for (const siteId in sites_data) {
      if (!result[siteId]) result[siteId] = []
      result[siteId].push({
        entry_ts,
        moisture_percent: sites_data[siteId].moisture_percent,
      })
    }
  }

  return result
}

export default function AllSitesMoisturePlots() {
  const [siteData, setSiteData] = useState<SiteAggregatedData>({})
  const [loading, setLoading] = useState(true)


  useEffect(() => {
    async function fetchSoilMoistureData() {
      try {
        const now = new Date()
        const prevDate = new Date()
        prevDate.setDate(now.getDate() - 10)

        const endDateStr = formatDate(now)
        const startDateStr = formatDate(prevDate)
        const res = await fetch(`/api/field/soil-moisture-data?start_date=${startDateStr}&end_date=${endDateStr}`)
        const data = await res.json()
        console.log(data);
        const aggregated = aggregateBySiteId(data)
        setSiteData(aggregated)
      } catch (err) {
        console.error("Failed to fetch soil moisture data", err)
      } finally {
        setLoading(false)
      }
    }

    fetchSoilMoistureData()
  }, [])

  const defaultSiteId = Object.keys(siteData)[0]

  return (
    <div className="m-8">
      {loading ? (
        <p>Loading...</p>
      ) : (
        <Tabs defaultValue={defaultSiteId}>
          <TabsList className="flex flex-wrap">
            {Object.keys(siteData).map((siteId) => (
              <TabsTrigger key={siteId} value={siteId}>
                {siteId}
              </TabsTrigger>
            ))}
          </TabsList>

          {Object.keys(siteData).map((siteId) => (
            <TabsContent key={siteId} value={siteId}>
              <MoistureChart siteData={siteData} siteId={siteId} />
            </TabsContent>
          ))}
        </Tabs>
      )}
    </div>
  )
}
