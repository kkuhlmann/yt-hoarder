import "fake-indexeddb/auto"

import { describe, expect, it } from "vitest"

const DB_NAME = "yt-hoarder-offline"

/** A database exactly as the version-2 build left it, holding one queued position. */
async function openVersion2(): Promise<IDBDatabase> {
  const open = indexedDB.open(DB_NAME, 2)
  open.onupgradeneeded = () => {
    const db = open.result
    db.createObjectStore("items", { keyPath: "id" })
    db.createObjectStore("chunks", { keyPath: ["mediaId", "index"] })
    db.createObjectStore("meta", { keyPath: "id" })
    db.createObjectStore("assets", { keyPath: ["mediaId", "kind"] })
    db.createObjectStore("outbox", { keyPath: "mediaId" })
    db.createObjectStore("kv", { keyPath: "key" })
    db.createObjectStore("playlists", { keyPath: "id" })
  }
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    open.onsuccess = () => resolve(open.result)
    open.onerror = () => reject(open.error)
  })
  const tx = db.transaction("outbox", "readwrite")
  tx.objectStore("outbox").put({ mediaId: 4, playbackPosition: 12, lastAccessed: "x" })
  await new Promise((resolve) => (tx.oncomplete = resolve))
  return db
}

describe("upgrading the offline database to version 3", () => {
  it("adds the play-session store and keeps what version 2 held", async () => {
    // The version-2 build registered no versionchange handler, so its connection is
    // closed here as reloading that tab would close it.
    ;(await openVersion2()).close()

    const { openOfflineDb, readOutbox, readPendingSessions } = await import("./offlineDb")
    const db = await openOfflineDb()
    expect(db.version).toBe(3)
    expect(Array.from(db.objectStoreNames)).toContain("playSessions")
    expect(await readOutbox()).toEqual([{ mediaId: 4, playbackPosition: 12, lastAccessed: "x" }])
    expect(await readPendingSessions(1)).toEqual([])
  })
})
