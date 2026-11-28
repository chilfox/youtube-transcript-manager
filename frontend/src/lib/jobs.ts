import { createContext, useContext } from 'react'

import type {
  Job,
  JobAddedEvent,
  JobVideo,
  SnapshotEvent,
  VideoChangedEvent,
  VideoStatus,
} from '@/lib/api'

export const FINISHED: ReadonlySet<VideoStatus> = new Set(['done', 'failed'])

export function isFinished(video: JobVideo): boolean {
  return FINISHED.has(video.status)
}

/** What the dashboard knows of the Jobs, as followed over the Job stream. */
export interface JobsState {
  /** Every Job, in submission order. */
  jobs: Job[]
  /** The last change applied; null until a snapshot arrives. */
  seq: number | null
  /**
   * Counts the changes found missing from the stream. Each one drops what is known until
   * a fresh snapshot arrives: the stream reconnects whenever this count changes.
   */
  resyncs: number
  /**
   * Counts changes Jobs made to the library while the dashboard watched (a Collection
   * created, a video added or finished), so library views know to refresh.
   */
  libraryChanges: number
}

export const INITIAL_JOBS: JobsState = { jobs: [], seq: null, resyncs: 0, libraryChanges: 0 }

export type JobsAction =
  | { type: 'snapshot'; event: SnapshotEvent }
  | { type: 'job'; event: JobAddedEvent }
  | { type: 'video'; event: VideoChangedEvent }

/**
 * Applies the Job stream. A snapshot (sent on every connection, including reconnects)
 * replaces everything; a change is applied only if it is the next one after what is
 * known, so a change is never applied twice or out of order. A change that skips ahead
 * means one was missed: what is known is stale until a fresh snapshot replaces it.
 */
export function jobsReducer(state: JobsState, action: JobsAction): JobsState {
  if (action.type === 'snapshot') {
    const { seq, jobs } = action.event
    // After a reconnect, anything may have changed while the stream was down.
    const reconnected = state.seq !== null || state.resyncs > 0
    return { ...state, jobs, seq, libraryChanges: state.libraryChanges + (reconnected ? 1 : 0) }
  }
  if (state.seq === null || action.event.seq <= state.seq) return state
  if (action.event.seq !== state.seq + 1) {
    return { ...state, seq: null, resyncs: state.resyncs + 1 }
  }
  if (action.type === 'job') {
    // Submitting a playlist creates its Collection.
    return {
      ...state,
      seq: action.event.seq,
      jobs: [...state.jobs, action.event.job],
      libraryChanges: state.libraryChanges + 1,
    }
  }
  const { job_id, position, video, seq } = action.event
  let previous: JobVideo | undefined
  const jobs = state.jobs.map((job) => {
    if (job.id !== job_id) return job
    previous = job.videos[position]
    return { ...job, videos: job.videos.map((current, i) => (i === position ? video : current)) }
  })
  const changedLibrary = isFinished(video) || video.file !== (previous?.file ?? null)
  return { ...state, jobs, seq, libraryChanges: state.libraryChanges + (changedLibrary ? 1 : 0) }
}

export interface JobsContextValue extends JobsState {
  /** Whether the Job stream is connected; it reconnects by itself. */
  connected: boolean
}

export const JobsContext = createContext<JobsContextValue>({ ...INITIAL_JOBS, connected: false })

export function useJobs(): JobsContextValue {
  return useContext(JobsContext)
}
