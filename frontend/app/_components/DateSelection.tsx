"use client"

import { useState } from "react"
import { Button } from "@/components/ui/button"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"
import { CalendarIcon } from "@heroicons/react/24/outline"
import { format } from "date-fns"
import { DayPicker } from "@daypicker/react"
import { matrixDayPickerClassNames } from "./dayPickerTheme"
import { cn } from "@/lib/utils"

type DateSelectionProps = {
  label: string
  className?: string
  date: Date | null | undefined
  setDate: (date: Date | null) => void
  options: any
  setOptions: (options: any) => void
}

export default function DateSelection({
  label,
  className,
  date,
  setDate,
  options,
  setOptions,
}: DateSelectionProps) {
  const [open, setOpen] = useState(false)

  const handleDateChange = (selectedDate: Date | undefined) => {
    if (selectedDate) {
      setDate(selectedDate)
      const value = selectedDate.toISOString()
      setOptions({ ...options, date_filter: value })
      setOpen(false)
    }
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          className={cn(
            "w-full justify-start text-left font-mono h-9",
            !date && "text-text-muted",
            className
          )}
        >
          <CalendarIcon className="mr-2 h-4 w-4" />
          {date ? format(date, "PPP") : <span>{label}</span>}
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-auto p-0" align="start">
        <DayPicker
          mode="single"
          selected={date || undefined}
          onSelect={handleDateChange}
          captionLayout="dropdown"
          classNames={matrixDayPickerClassNames()}
        />
      </PopoverContent>
    </Popover>
  )
}
