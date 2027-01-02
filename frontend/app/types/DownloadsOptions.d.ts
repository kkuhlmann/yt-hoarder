import type { MediaMode } from "@/app/_components/downloadOptions"

export interface DownloadOptionsType {
  download_playlist: boolean
  mode: MediaMode
  overwrite: boolean
  url: string
  generate_transcript: boolean
  download_quality: string
  audio_quality: string
}

export type DownloadOptionsProps = {
  options: DownloadOptionsType
  setOptions: (downloadOptions: DownloadOptionsType) => void
}

export type TagInfo = {
  id: number
  name: string
}

export type Download = {
  media_details_id: number
  title: string
  channel: string
  media_type: string
  url: string
  file_path?: string
  file_size_bytes?: number
  transcript_task_progress?: number
  transcript_task_status?: string
  created_at?: string
  downloaded_at?: string
  release_timestamp?: string
  duration?: number
  thumbnail_path?: string
  playback_position?: number
  last_accessed?: string
  /** Times the viewer has played it, from their play history. */
  play_count?: number
  status?: string
  transcript_block_count?: number
  owner_id?: number
  rating?: number | null
  tags?: TagInfo[]
  /** The YouTube video id, null for another site: what an item with no file is cut from. */
  youtube_id?: string | null
  needs_details?: boolean
  /** The download turning an item with no file into audio or video, while it runs. */
  upgrade_task?: UpgradeTask | null
}

export type UpgradeTask = {
  status: string
  progress: number | null
  media_type: string
  task_id: string
  /** The task record's id, which stays the same across retries; null until the poll has it. */
  record_id: number | null
}

export type { SortDirection } from "@/app/_hooks/useTriStateSort"

// Grouping ("group by" folder view) on the Downloads grid
export type GroupDim = "channel" | "tag" | "downloaded" | "released" | "watched"

export type MediaGroup = {
  key: string
  label: string
  count: number
  total_duration: number
  total_size_bytes: number
  min_date: string | null
  max_date: string | null
  video_count: number
  audio_count: number
  transcript_count: number
  stream_count: number
  sample_media_ids: number[]
}

// Filter applied when drilling into a group folder's media (leaf view).
export type GroupLeafFilter = {
  channel?: string
  untagged?: boolean
  dateField?: "downloaded" | "released" | "watched"
  year?: number
  month?: number
  /** Watched only: it drills one level deeper, to the day. */
  day?: number
}

export type MediaStats = {
  total_downloads: number
  total_transcript_blocks: number
  downloads_with_transcripts: number
}
