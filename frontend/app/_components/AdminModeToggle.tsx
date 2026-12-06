import { EyeIcon } from "@heroicons/react/24/outline"
import { cn } from "@/lib/utils"

export function AdminModeToggle({ active, onToggle }: { active: boolean; onToggle: () => void }) {
  return (
    <button
      onClick={onToggle}
      className={cn(
        "hidden sm:flex items-center gap-1 px-2 py-1 text-xs font-mono rounded transition-colors",
        active
          ? "bg-status-warning/20 text-text-primary border border-status-warning"
          : "text-text-muted hover:text-text-secondary"
      )}
      title={active ? "Admin view: seeing all users' data" : "Toggle admin view"}
    >
      <EyeIcon className="w-3.5 h-3.5" />
      {active && <span>Admin</span>}
    </button>
  )
}
