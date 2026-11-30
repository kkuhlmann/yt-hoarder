import { getDefaultClassNames } from "@daypicker/react"

/** The app's DayPicker look, shared by every calendar popover. */
export function matrixDayPickerClassNames() {
  const defaults = getDefaultClassNames()
  return {
    root: `${defaults.root} rdp-matrix bg-bg-terminal p-3 font-mono`,
    months: `${defaults.months}`,
    month: `${defaults.month}`,
    month_caption: `${defaults.month_caption} text-text-primary font-mono text-sm mb-2`,
    caption_label: `${defaults.caption_label} text-text-primary`,
    nav: `${defaults.nav} flex gap-1`,
    button_previous: `${defaults.button_previous} text-text-secondary hover:text-matrix hover:bg-matrix/10 rounded p-1`,
    button_next: `${defaults.button_next} text-text-secondary hover:text-matrix hover:bg-matrix/10 rounded p-1`,
    chevron: `fill-current`,
    dropdowns: `${defaults.dropdowns} flex gap-2`,
    dropdown: `${defaults.dropdown} rdp-dropdown-matrix`,
    dropdown_root: `${defaults.dropdown_root}`,
    weekdays: `${defaults.weekdays}`,
    weekday: `${defaults.weekday} text-text-muted font-mono text-xs`,
    week: `${defaults.week}`,
    day: `${defaults.day} text-text-primary hover:bg-matrix/10 rounded text-sm`,
    day_button: `${defaults.day_button} w-8 h-8 flex items-center justify-center rounded transition-colors`,
    today: `${defaults.today} border border-matrix/50`,
    selected: `bg-matrix text-(--btn-text) font-semibold`,
    outside: `${defaults.outside} text-text-muted/50`,
    disabled: `${defaults.disabled} text-text-muted/30`,
    hidden: `${defaults.hidden}`,
  }
}
