import { useCallback, useEffect, useState } from 'react'

export type Loaded<T> =
  | { state: 'loading' }
  | { state: 'failed'; message: string }
  | { state: 'ready'; value: T }

/**
 * Loads `load()` and loads it again whenever the window regains focus, so changes made in
 * Finder show up when the user comes back. `reload` refreshes on demand.
 */
export function useRefreshing<T>(load: () => Promise<T>): [Loaded<T>, () => void] {
  const [loaded, setLoaded] = useState<Loaded<T>>({ state: 'loading' })

  const reload = useCallback(() => {
    load()
      .then((value) => setLoaded({ state: 'ready', value }))
      .catch((error: unknown) =>
        setLoaded({ state: 'failed', message: error instanceof Error ? error.message : String(error) }),
      )
  }, [load])

  useEffect(() => {
    reload()
    window.addEventListener('focus', reload)
    return () => window.removeEventListener('focus', reload)
  }, [reload])

  return [loaded, reload]
}
