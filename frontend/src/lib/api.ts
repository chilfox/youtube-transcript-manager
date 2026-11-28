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

/** An API call failed. `fields` holds per-field messages when the server rejected input. */
export class ApiError extends Error {
  readonly status: number
  readonly fields: Partial<Record<string, string>>

  constructor(status: number, message: string, fields: Partial<Record<string, string>> = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fields = fields
  }
}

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
    const { detail, fields } = (body ?? {}) as { detail?: unknown; fields?: unknown }
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : `Request failed (${response.status})`,
      typeof fields === 'object' && fields !== null
        ? (fields as Partial<Record<string, string>>)
        : {},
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
