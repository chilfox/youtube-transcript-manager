import { useEffect, useMemo, useReducer, useState, type ReactNode } from 'react'

import {
  JOB_EVENTS_URL,
  type JobAddedEvent,
  type SnapshotEvent,
  type VideoChangedEvent,
} from '@/lib/api'
import { INITIAL_JOBS, JobsContext, jobsReducer, type JobsAction } from '@/lib/jobs'

/** Follows the Job stream for the whole dashboard. */
export function JobsProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(jobsReducer, INITIAL_JOBS)
  const [connected, setConnected] = useState(false)

  useEffect(() => {
    const source = new EventSource(JOB_EVENTS_URL)
    function on<T>(type: JobsAction['type'], wrap: (event: T) => JobsAction) {
      source.addEventListener(type, (message: MessageEvent<string>) => {
        dispatch(wrap(JSON.parse(message.data) as T))
      })
    }
    on<SnapshotEvent>('snapshot', (event) => ({ type: 'snapshot', event }))
    on<JobAddedEvent>('job', (event) => ({ type: 'job', event }))
    on<VideoChangedEvent>('video', (event) => ({ type: 'video', event }))
    source.addEventListener('open', () => setConnected(true))
    // The browser reconnects by itself; the server then starts again with a snapshot.
    source.addEventListener('error', () => setConnected(false))
    return () => source.close()
    // A missed change (`resyncs`) needs a fresh snapshot, which a new connection starts with.
  }, [state.resyncs])

  const value = useMemo(() => ({ ...state, connected }), [state, connected])
  return <JobsContext value={value}>{children}</JobsContext>
}
