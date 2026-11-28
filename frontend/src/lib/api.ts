export type MaxResolution = 480 | 720 | 1080

export const MAX_RESOLUTIONS: readonly MaxResolution[] = [480, 720, 1080]

export interface Settings {
  library_root: string
  max_resolution: MaxResolution
  use_youtube_subtitles: boolean
  concurrent_downloads: number
  connections_per_video: number
  transcription_workers: number
}

export type SettingsField = keyof Settings

/**
 * An API call failed. `fields` holds per-field messages when the server rejected input;
 * `failure` says why YouTube could not be asked, when that was the reason.
 */
export class ApiError extends Error {
  readonly status: number
  readonly fields: Partial<Record<string, string>>
  readonly failure: FailureKind | null

  constructor(
    status: number,
    message: string,
    fields: Partial<Record<string, string>> = {},
    failure: FailureKind | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fields = fields
    this.failure = failure
  }
}

const FAILURE_KINDS: readonly unknown[] = ['unavailable', 'temporary', 'error'] satisfies FailureKind[]

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...init?.headers },
    })
  } catch {
    throw new ApiError(0, 'Cannot reach the server. Is it still running?')
  }
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const { detail, fields, failure } = (body ?? {}) as {
      detail?: unknown
      fields?: unknown
      failure?: unknown
    }
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : `Request failed (${response.status})`,
      typeof fields === 'object' && fields !== null
        ? (fields as Partial<Record<string, string>>)
        : {},
      FAILURE_KINDS.includes(failure) ? (failure as FailureKind) : null,
    )
  }
  return body as T
}

export function getSettings(): Promise<Settings> {
  return request<Settings>('/api/settings')
}

export function updateSettings(settings: Settings): Promise<Settings> {
  return request<Settings>('/api/settings', { method: 'PUT', body: JSON.stringify(settings) })
}

/** `linked`: remembers the YouTube playlist it came from. `unlinked`: e.g. made in Finder. */
export type CollectionKind = 'singles' | 'linked' | 'unlinked'

export type TranscriptSource = 'youtube' | 'speech_model'

export interface Collection {
  name: string
  kind: CollectionKind
  video_count: number
}

export interface Video {
  /** Identifies the video within its Collection. */
  file: string
  /** The YouTube id when known, for correlating with Jobs. */
  video_id: string | null
  title: string
  url: string | null
  index: number | null
  added_at: string
  has_transcript: boolean
  /** Where the Transcript came from; null without a Transcript or when unknown. */
  transcript_source: TranscriptSource | null
}

/**
 * `queued`: waiting for a download slot. `downloading`: `progress` holds the percentage.
 * `downloaded`: in its Collection, waiting for a transcription worker. `transcribing`: its
 * Transcript is being made. `done` / `failed`: finished; `error` says why it failed.
 */
export type VideoStatus =
  | 'queued'
  | 'downloading'
  | 'downloaded'
  | 'transcribing'
  | 'done'
  | 'failed'

/**
 * Why a video failed. `unavailable`: the video is out of reach on YouTube (private,
 * members-only, age-restricted, removed, ...). `temporary`: a network problem or YouTube
 * limiting requests; retrying later should work. `error`: anything else.
 */
export type FailureKind = 'unavailable' | 'temporary' | 'error'

export interface JobVideo {
  /** The YouTube id; null for a video the tool did not download (e.g. added in Finder). */
  video_id: string | null
  title: string
  collection: string
  status: VideoStatus
  /** Download percentage (0-100) while downloading, otherwise null. */
  progress: number | null
  /** The video's file in its Collection once downloaded. */
  file: string | null
  /** Why the video failed, for the user. */
  error: string | null
  failure: FailureKind | null
}

export interface Job {
  id: number
  /** The submitted URL; null for a Job the tool started itself (transcribing on startup). */
  url: string | null
  /** The playlist's title, or the video's for a video submitted on its own. */
  title: string
  collection: string
  /** The library root the Job works in: the one when it was posted, even if it has changed. */
  library_root: string
  submitted_at: string
  videos: JobVideo[]
}

/** The Job stream starts with every Job as of change `seq`... */
export interface SnapshotEvent {
  seq: number
  jobs: Job[]
}

/** ...then numbers each change after it: a new Job... */
export interface JobAddedEvent {
  seq: number
  job: Job
}

/** ...or a video's new state. `position` is the video's 0-based place in its Job. */
export interface VideoChangedEvent {
  seq: number
  job_id: number
  position: number
  video: JobVideo
}

/** The server-sent event stream of Job changes (events `snapshot`, `job` and `video`). */
export const JOB_EVENTS_URL = '/api/events'

/** A submission's Job. `notice` is set when it was already active, so no new Job started. */
export interface SubmittedJob extends Job {
  notice: string | null
}

export function submitUrl(url: string): Promise<SubmittedJob> {
  return request<SubmittedJob>('/api/jobs', { method: 'POST', body: JSON.stringify({ url }) })
}

/** Work on a failed video again; `position` is its 0-based place in its Job. */
export function retryVideo(jobId: number, position: number): Promise<Job> {
  return request<Job>(`/api/jobs/${jobId}/videos/${position}/retry`, { method: 'POST' })
}

export function getCollections(): Promise<Collection[]> {
  return request<Collection[]>('/api/collections')
}

function collectionPath(collection: string): string {
  return `/api/collections/${encodeURIComponent(collection)}`
}

/** Re-run a Linked Collection from its playlist: download what is missing, transcribe what has no Transcript. */
export function updateCollection(collection: string): Promise<SubmittedJob> {
  return request<SubmittedJob>(`${collectionPath(collection)}/update`, { method: 'POST' })
}

export function getVideos(collection: string): Promise<Video[]> {
  return request<Video[]>(`${collectionPath(collection)}/videos`)
}

export function openVideo(collection: string, file: string): Promise<void> {
  return request<void>(`${collectionPath(collection)}/videos/${encodeURIComponent(file)}/open`, {
    method: 'POST',
  })
}
