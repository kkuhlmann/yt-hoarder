"use client"

import { useCallback } from "react"
import axios from "axios"
import toast from "react-hot-toast"

import { useAuth } from "@/app/context/AuthContext"
import { apiUrl } from "@/app/lib/api"
import { historyApi } from "@/app/lib/historyApi"

/** The account menu's "Keep play history stats" switch. Turning it off pauses; it deletes nothing. */
export function usePlayHistoryPreference() {
  const { user, refreshAuth } = useAuth()
  const keepPlayHistory = user?.keep_play_history !== false

  const setKeepPlayHistory = useCallback(
    async (enabled: boolean) => {
      try {
        await axios.put(apiUrl(historyApi.preference), { enabled })
        await refreshAuth()
        toast.success(
          enabled
            ? "Play history is on"
            : "Play history paused. What's already recorded is kept."
        )
      } catch {
        toast.error("Couldn't change the play history setting")
      }
    },
    [refreshAuth]
  )

  return { keepPlayHistory, setKeepPlayHistory }
}
