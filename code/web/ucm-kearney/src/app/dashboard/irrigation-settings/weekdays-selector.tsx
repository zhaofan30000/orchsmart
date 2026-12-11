import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

export function dateFormat(dateString: string) {
  return new Date(dateString).toLocaleDateString("en-US", {
    weekday: "short",
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

function formatMMDD(date: Date) {
  return date.toLocaleDateString("en-US", {
    month: "2-digit",
    day: "2-digit",
    timeZone: "UTC",
  });
}

const weekdayNames = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export default function WeekdaysSelector({ weekSettings }: { weekSettings: any }) {
  const startDate = new Date(weekSettings.start_date);
  const dateHeaders = Array.from({ length: 7 }, (_, i) => {
    const date = new Date(startDate);
    date.setUTCDate(startDate.getUTCDate() + i);
    return `${weekdayNames[i]} (${formatMMDD(date)})`;
  });

  return (
    <div className="m-8">
      <h3 className="text-lg font-semibold mb-4">
        {dateFormat(weekSettings.start_date)} to {dateFormat(weekSettings.end_date)}
      </h3>
      <h3 className="text-lg font-semibold mb-4">
        Previous week's ET loss (in): {weekSettings.total_irr_required_in ?? "yet to calculate"}
      </h3>

      <Table>
        <TableHeader>
          <TableRow>
            {dateHeaders.map((label, index) => (
              <TableHead key={index}>{label}</TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            {weekSettings.et_irr_days.map((day: boolean, index: number) => (
              <TableCell key={index}>
                <input type="checkbox" checked={day} readOnly />
              </TableCell>
            ))}
          </TableRow>
        </TableBody>
      </Table>
    </div>
  );
}
