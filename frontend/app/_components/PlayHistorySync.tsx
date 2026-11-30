"use client"

import { useEffect } from "react"

import { useAuth } from "@/app/context/AuthContext"
import { useOffline } from "@/app/context/OfflineContext"
import { installUnloadHooks, playHistory } from "@/app/lib/playHistory"

/**
 * Points the play-history recorder at the signed-in user, and sends plays queued while
 * offline once there is a server and a user to send them as.
 *
 * Inside the auth provider on purpose: queued plays carry their user, and sending them
 * before the identity is known (or under someone else's cookie) would misfile them.
 */
export function PlayHistorySync() {
  const { user } = useAuth()
  const { offlineMode } = useOffline()
  const userId = user?.id ?? null
  // Absent means a build that predates the switch, which defaulted to recording.
  const enabled = user?.keep_play_history !== false

  useEffect(() => {
    installUnloadHooks()
    playHistory.configure({ userId, enabled })
    if (userId !== null && !offlineMode) void playHistory.flushPending()
  }, [userId, enabled, offlineMode])

  return null
}
