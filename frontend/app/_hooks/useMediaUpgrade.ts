"use client"

import { useCallback, useState } from "react"
import axios from "axios"
import toast from "react-hot-toast"
import { apiUrl, errorMessage } from "@/app/lib/api"
import {
  type UpgradeTarget,
  upgradeRequestBody,
  upgradeStartedMessage,
} from "@/app/lib/mediaUpgrade"

/** What the server made of an upgrade request. */
export type UpgradeStarted = {
  /** The task the download runs as (its RESOLVING placeholder until populate adopts it). */
  taskId: string | null
  /** The caller's own item, when it is the one changing; null if they get a row of their own. */
  inPlaceMediaId: number | null
}

/** Submits an upgrade (see lib/mediaUpgrade.ts); `pending` is the target in flight. */
export function useMediaUpgrade() {
  const [pending, setPending] = useState<UpgradeTarget | null>(null)

  const upgrade = useCallback(
    async (
      url: string,
      from: string,
      target: UpgradeTarget,
      quality?: string
    ): Promise<UpgradeStarted | null> => {
      setPending(target)
      try {
        const { data } = await axios.post(apiUrl("/ytdl/"), upgradeRequestBody(url, target, quality))
        const started: UpgradeStarted = {
          taskId: data?.task_id ?? null,
          inPlaceMediaId: data?.in_place_media_details_id ?? null,
        }
        toast.success(
          data?.message ?? upgradeStartedMessage(target, from, started.inPlaceMediaId !== null)
        )
        return started
      } catch (error) {
        // The server's 409s already say why: already downloaded, a cancelled task holding
        // the URL, or a deletion that needs Overwrite.
        toast.error(errorMessage(error, "Could not start the download"))
        return null
      } finally {
        setPending(null)
      }
    },
    [],
  )

  return { upgrade, pending }
}
