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

/** Submits an upgrade (see lib/mediaUpgrade.ts); `pending` is the target in flight. */
export function useMediaUpgrade() {
  const [pending, setPending] = useState<UpgradeTarget | null>(null)

  const upgrade = useCallback(
    async (url: string, from: string, target: UpgradeTarget, quality?: string) => {
      setPending(target)
      try {
        await axios.post(apiUrl("/ytdl/"), upgradeRequestBody(url, target, quality))
        toast.success(upgradeStartedMessage(target, from))
      } catch (error) {
        // The server's 409s already say why: already downloaded, a cancelled task holding
        // the URL, or a deletion that needs Overwrite.
        toast.error(errorMessage(error, "Could not start the download"))
      } finally {
        setPending(null)
      }
    },
    [],
  )

  return { upgrade, pending }
}
