"use client"

import { useRouter } from "next/navigation"
import { Loader2Icon } from "lucide-react"
import { useForm } from "react-hook-form"
import { useState } from "react"
import { z } from "zod"
import { zodResolver } from "@hookform/resolvers/zod"
import { SetHeaderTitle } from "@/components/set-header-title"
import {
  Form, FormControl, FormField, FormItem, FormLabel, FormMessage,
} from "@/components/ui/form"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"

const FormSchema = z.object({
  datetime: z
    .date()
    .refine((val) => val.getTime() > Date.now() + 2 * 60 * 1000, {
      message: "Start time must be at least 2 minutes from now.",
    }),
  valve_type: z.enum(["AI", "TRAD"]),
  duration: z.number().int().positive(),
  row_no: z.number().optional(),
}).superRefine((data, ctx) => {
  if (data.valve_type === "AI") {
    if (data.row_no === undefined || ![1, 3, 7, 9].includes(data.row_no)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["row_no"],
        message: "Row No. is required for AI and must be 1, 3, 7, or 9.",
      })
    }
  }
})

export default function FormPage() {
  const router = useRouter()
  const [isScheduling, setIsScheduling] = useState(false)

  const form = useForm<z.infer<typeof FormSchema>>({
    resolver: zodResolver(FormSchema),
    defaultValues: {
      datetime: new Date(new Date().getTime() + 3 * 60 * 1000),
      valve_type: "TRAD",
      duration: 10,
      row_no: undefined,
    },
  })

  const watchValve = form.watch("valve_type")

  async function onSubmit(data: z.infer<typeof FormSchema>) {
    setIsScheduling(true)

    try {
      const res = await fetch("/api/schedules", {
        method: "POST",
        body: JSON.stringify(data),
      })

      await new Promise((resolve) => setTimeout(resolve, 1000))
      const response = await fetch(`/api/field/run-schedule-script`, { method: "POST" })

      if (!response.ok) {
        alert("Scheduling failed")
        setIsScheduling(false)
        return
      }

      if (res.ok) {
        router.push("/dashboard")
      } else {
        alert("Submission failed.")
        setIsScheduling(false)
      }
    } catch (err: any) {
      console.error(err)
      alert("Unexpected error: " + err.message)
      setIsScheduling(false)
    }
  }

  return (
    <div className="max-w-md mx-auto py-10">
      <SetHeaderTitle title="Add a schedule" />
      <Form {...form}>
        <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-6">
          <FormField
            control={form.control}
            name="datetime"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Starting Time of Irrigation</FormLabel>
                <FormControl>
                  <Input
                    type="datetime-local"
                    {...field}
                    value={
                      field.value
                        ? new Date(
                            field.value.getTime() -
                              field.value.getTimezoneOffset() * 60000
                          )
                            .toISOString()
                            .slice(0, 16)
                        : ""
                    }
                    onChange={(e) => field.onChange(new Date(e.target.value))}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="valve_type"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Rows Type</FormLabel>
                <FormControl>
                  <RadioGroup
                    onValueChange={field.onChange}
                    defaultValue={field.value}
                    className="flex space-x-6"
                  >
                    <FormItem className="flex items-center space-x-2">
                      <FormControl>
                        <RadioGroupItem value="AI" />
                      </FormControl>
                      <FormLabel className="m-0">AI</FormLabel>
                    </FormItem>

                    <FormItem className="flex items-center space-x-2">
                      <FormControl>
                        <RadioGroupItem value="TRAD" />
                      </FormControl>
                      <FormLabel className="m-0">Traditional</FormLabel>
                    </FormItem>
                  </RadioGroup>
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          {watchValve === "AI" && (
            <FormField
              control={form.control}
              name="row_no"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Row No.</FormLabel>
                  <FormControl>
                    <select
                      className="w-full h-10 rounded-md border border-input bg-background px-3 py-2 text-sm"
                      value={field.value ?? ""}
                      onChange={(e) =>
                        field.onChange(
                          e.target.value === "" ? undefined : Number(e.target.value)
                        )
                      }
                    >
                      <option value="">Select row</option>
                      <option value={1}>1</option>
                      <option value={3}>3</option>
                      <option value={7}>7</option>
                      <option value={9}>9</option>
                    </select>
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          )}

          <FormField
            control={form.control}
            name="duration"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Duration (mins)</FormLabel>
                <FormControl>
                  <Input
                    type="number"
                    inputMode="numeric"
                    min={0}
                    {...field}
                    onChange={(e) => field.onChange(Number(e.target.value))}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          {isScheduling ? (
            <Button size="sm" disabled>
              <Loader2Icon className="animate-spin mr-2 h-4 w-4" />
              Please wait
            </Button>
          ) : (
            <Button type="submit" className="w-full">
              Submit
            </Button>
          )}
        </form>
      </Form>
    </div>
  )
}
