"use client"

import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip
} from "recharts"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  ChartConfig,
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
} from "@/components/ui/chart"
import { SetHeaderTitle } from "@/components/set-header-title"

type MoistureDataPoint = {
  entry_ts: string
  moisture_percent: number
}

type SiteData = {
  [siteId: string]: MoistureDataPoint[]
}

const chartConfig: ChartConfig = {
  desktop: {
    label: "Soil Moisture",
    color: "hsl(var(--chart-1))",
  },
}

function getYAxisDomain(data: MoistureDataPoint[], padding = 0.05): [number, number] {
  const values = data.map(d => d.moisture_percent)
  const min = Math.min(...values)
  const max = Math.max(...values)
  const range = max - min || 0.1
  return [
    Math.max(0, min - range * padding),
    Math.min(1, max + range * padding),
  ]
}

export default function MoistureChart({ siteData, siteId }: { siteData: SiteData, siteId: string }) {
  const chartData = siteData[siteId] || []
  const yDomain = getYAxisDomain(chartData)

  return (
    <div className="flex flex-col space-y-4 m-4">
      <SetHeaderTitle title="Reports" />
      <Card>
        <CardHeader>
          <CardTitle>Soil Water Content: Site {siteId}</CardTitle>
          <CardDescription>Last 10 days</CardDescription>
        </CardHeader>
        <CardContent>
          <ChartContainer config={chartConfig}>
            <ResponsiveContainer width="100%" height={400}>
              <LineChart
                data={chartData}
                margin={{
                  top: 20,
                  right: 12,
                  bottom: 30, 
                  left: 12,
                }}
              >
                <CartesianGrid vertical={false} />
                <XAxis
                  dataKey="entry_ts"
                  tickLine
                  axisLine={false}
                  tickMargin={8}
                  tickFormatter={(value) => {
                    const d = new Date(value)
                    return `${d.getMonth() + 1}/${d.getDate()} ${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`
                  }}
                  label={{
                    value: "Timestamp",
                    position: "insideBottom",
                    offset: -25,
                    style: { textAnchor: "middle", fill: "#555", fontSize: 12 }
                  }}
                />
                <YAxis
                  domain={yDomain}
                  tickFormatter={(v) => `${(v * 100).toFixed(0)}%`}
                  label={{
                    value: "Moisture Percent",
                    angle: -90,
                    position: "insideLeft",
                    offset: 10,
                    style: {
                      textAnchor: "middle",
                      fill: "#555",
                      fontSize: 12,
                    },
                  }}
                />
                <ReferenceLine y={0.90} stroke="red" strokeWidth={3} strokeDasharray="8 4" />
                <ReferenceLine y={0.72} stroke="green" strokeWidth={3} strokeDasharray="8 4" />
                <Tooltip
                  cursor={{ stroke: "#ccc", strokeWidth: 1 }}
                  formatter={(value: number) => [`${(value * 100).toFixed(2)}%`, "Moisture Percent"]}
                  labelFormatter={(label: string) => {
                    const d = new Date(label)
                    return `${d.getMonth() + 1}/${d.getDate()} ${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`
                  }}
                />
                <Line
                  dataKey="moisture_percent"
                  type="natural"
                  stroke="#00f"
                  strokeWidth={2}
                  dot={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </ChartContainer>
        </CardContent>
      </Card>
    </div>
  )
}
