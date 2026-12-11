"use client" 
import * as React from "react"
import {
  ColumnDef,
  ColumnFiltersState,
  SortingState,
  VisibilityState,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
} from "@tanstack/react-table"
import { ArrowUpDown, ChevronDown, MoreHorizontal } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog"

import { Input } from "@/components/ui/input"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"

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


export type Schedule = {
  _id: string
  _rev: string
  requested_start_time: string
  valve_type: string
  row_no?: string | number
  duration_mins: number
  status: "REQUESTED" | "QUEUED" | "VALVE_OFF",
  actual_start_time?: string,
  actual_stop_time?: string,
  planned_by?: string,
}

export const columns: ColumnDef<Schedule>[] = [
  {
    accessorKey: "requested_start_time",
    header: 'Requested Start Time',
    cell: ({ getValue }) => timeConvert(getValue() as string),
    filterFn: (row, columnId, filterValue) => {
      const raw = String(row.getValue(columnId));
      const formatted = timeConvert(raw);
      return formatted.toLowerCase().includes(filterValue.toLowerCase());
    },
  },
  {
  accessorKey: "valve_type",
  header: "Valve Type",
  cell: ({ getValue, row }) => {
    const valve = String(getValue() ?? "")
    const rn = (row.original as Schedule).row_no
    return rn != null && rn !== ""
      ? `${valve} (Row-${rn})`
      : valve
    },
  },
  {
    accessorKey: "planned_by",
    header: "Planned By",
  },
  {
    accessorKey: "duration_mins",
    header: "Duration (mins)",
  },
  {
    accessorKey: "status",
    header: "Status",
  },
  {
    accessorKey: "actual_start_time",
    header: "Actual Start Time",
    cell: ({ getValue }) => timeConvert(getValue() as string),
  },
  {
    accessorKey: "actual_stop_time",
    header: "Actual Stop Time",
    cell: ({ getValue }) => timeConvert(getValue() as string),
  },
  {
    id: "actions",
    header: "Action",
    cell: ({ row }) => {
      const schedule = row.original;
      
      return (
        <AlertDialog>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" className="h-8 w-8 p-0">
                <span className="sr-only">Open menu</span>
                <MoreHorizontal className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuLabel>Actions</DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem>Edit schedule</DropdownMenuItem>
              <AlertDialogTrigger asChild>
                <DropdownMenuItem className="text-red-600">
                  Delete schedule
                </DropdownMenuItem>
              </AlertDialogTrigger>
            </DropdownMenuContent>
          </DropdownMenu>
    
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Are you sure?</AlertDialogTitle>
              <AlertDialogDescription>
                This will  delete the {schedule.duration_mins} mins {schedule.valve_type} schedule starting at {timeConvert(schedule.requested_start_time)}, planned by {schedule.planned_by}.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Cancel</AlertDialogCancel>
              <AlertDialogAction
                className="bg-red-600 hover:bg-red-700 text-white"
                onClick={async () => {
                  try {
                    const res = await fetch("/api/schedules", {
                      method: "DELETE",
                      headers: {
                        "Content-Type": "application/json",
                      },
                      body: JSON.stringify({
                        id: schedule._id,
                        rev: schedule._rev,
                      }),
                    })
    
                    if (res.ok) {
                      window.location.reload()
                    } else {
                      const err = await res.json()
                      alert("Delete failed: " + err.error)
                    }
                  } catch (err: any) {
                    console.error(err)
                    alert("Unexpected error: " + err.message)
                  }
                }}
              >
                Confirm Delete
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )
    }
    
  }
]

export  function IrrigationTable({ data, sortingKey }: { 
  data: Schedule[], sortingKey: any }) {

  const [sorting, setSorting] = React.useState<SortingState>([sortingKey])
  const [columnFilters, setColumnFilters] = React.useState<ColumnFiltersState>(
    []
  )
  const [columnVisibility, setColumnVisibility] =
    React.useState<VisibilityState>({})
  const [rowSelection, setRowSelection] = React.useState({})
  console.log("PlannedIrrigation")
  console.log(data)
  const table = useReactTable({
    data,
    columns,
    onSortingChange: setSorting,
    onColumnFiltersChange: setColumnFilters,
    getCoreRowModel: getCoreRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    onColumnVisibilityChange: setColumnVisibility,
    onRowSelectionChange: setRowSelection,
    state: {
      sorting,
      columnFilters,
      columnVisibility,
      rowSelection,
    },
  })

  return (
    <div className="w-full">
      <div className="flex items-center py-4">
        <Input
          placeholder="Filter Req. Start Time..."
          value={(table.getColumn("requested_start_time")?.getFilterValue() as string) ?? ""}
          onChange={(event) =>
            table.getColumn("requested_start_time")?.setFilterValue(event.target.value)
          }
          className="max-w-sm"
        />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" className="ml-auto">
              Columns <ChevronDown />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {table
              .getAllColumns()
              .filter((column) => column.getCanHide())
              .map((column) => {
                return (
                  <DropdownMenuCheckboxItem
                    key={column.id}
                    className="capitalize"
                    checked={column.getIsVisible()}
                    onCheckedChange={(value) =>
                      column.toggleVisibility(!!value)
                    }
                  >
                    {column.id}
                  </DropdownMenuCheckboxItem>
                )
              })}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <div className="rounded-md border">
        <Table>
          <TableHeader>
            {table.getHeaderGroups().map((headerGroup) => (
              <TableRow key={headerGroup.id}>
                {headerGroup.headers.map((header) => {
                  return (
                    <TableHead key={header.id}>
                      {header.isPlaceholder
                        ? null
                        : flexRender(
                            header.column.columnDef.header,
                            header.getContext()
                          )}
                    </TableHead>
                  )
                })}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {table.getRowModel().rows?.length ? (
              table.getRowModel().rows.map((row) => (
                <TableRow
                  key={row.id}
                  data-state={row.getIsSelected() && "selected"}
                >
                  {row.getVisibleCells().map((cell) => (
                    <TableCell key={cell.id}>
                      {flexRender(
                        cell.column.columnDef.cell,
                        cell.getContext()
                      )}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell
                  colSpan={columns.length}
                  className="h-24 text-center"
                >
                  No results.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
      <div className="flex items-center justify-end space-x-2 py-4">
        <div className="space-x-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => table.previousPage()}
            disabled={!table.getCanPreviousPage()}
          >
            Previous
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => table.nextPage()}
            disabled={!table.getCanNextPage()}
          >
            Next
          </Button>
        </div>
      </div>
    </div>
  )
}
