import { ChevronRight, CircleAlert, Info, RefreshCw, WifiOff } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { JobsPanel } from '@/components/JobsPanel'
import { Input } from '@/components/ui/input'
import {
  ApiError,
  getCollections,
  submitUrl,
  updateCollection,
  type Collection,
} from '@/lib/api'
import { useJobs } from '@/lib/jobs'
import { cn } from '@/lib/utils'
import { useRefreshing } from '@/lib/useRefreshing'

function countLabel(count: number): string {
  return count === 1 ? '1 video' : `${count} videos`
}

/**
 * What submitting the last URL said: why it was rejected, that YouTube could not be asked
 * for now (`unreachable`: submitting it again later should work), or that its Job was active.
 */
type Outcome = { kind: 'rejected' | 'unreachable' | 'notice'; message: string } | null

const OUTCOME = {
  rejected: { icon: CircleAlert, role: 'alert', className: 'text-destructive' },
  unreachable: { icon: WifiOff, role: 'alert', className: 'text-amber-700 dark:text-amber-500' },
  notice: { icon: Info, role: 'status', className: 'text-muted-foreground' },
} as const

function SubmitCard({ onSubmitted }: { onSubmitted: () => void }) {
  const [url, setUrl] = useState('')
  const [working, setWorking] = useState(false)
  const [outcome, setOutcome] = useState<Outcome>(null)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!url.trim()) return
    setWorking(true)
    setOutcome(null)
    try {
      const { notice } = await submitUrl(url)
      // The Job now shows in the Jobs panel.
      setUrl('')
      if (notice) setOutcome({ kind: 'notice', message: notice })
      onSubmitted()
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      // A rejected URL is the user's to fix, and one YouTube could not be asked about is
      // theirs to submit again, so both stay next to it.
      if (error instanceof ApiError && error.failure === 'temporary') {
        setOutcome({ kind: 'unreachable', message })
      } else if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        setOutcome({ kind: 'rejected', message })
      } else {
        toast.error(message)
      }
    } finally {
      setWorking(false)
    }
  }

  return (
    <Card className="w-full">
      <CardHeader>
        <CardTitle>Add videos</CardTitle>
        <CardDescription>
          Paste a YouTube video URL to download it into Singles, or a playlist URL to download
          the whole playlist into its own Collection.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="flex flex-col gap-2">
          <div className="flex gap-2">
            <Input
              aria-label="YouTube URL"
              aria-invalid={outcome?.kind === 'rejected' || undefined}
              aria-describedby={outcome ? 'submit-outcome' : undefined}
              placeholder="https://www.youtube.com/watch?v=…"
              value={url}
              spellCheck={false}
              disabled={working}
              onChange={(event) => {
                setUrl(event.target.value)
                setOutcome(null)
              }}
            />
            {/* Wide enough for every label, so the field does not shift. */}
            <Button type="submit" className="w-24" disabled={working || !url.trim()}>
              {working ? 'Adding…' : outcome?.kind === 'unreachable' ? 'Try again' : 'Download'}
            </Button>
          </div>
          {outcome && <OutcomeMessage outcome={outcome} />}
        </form>
      </CardContent>
    </Card>
  )
}

function OutcomeMessage({ outcome }: { outcome: NonNullable<Outcome> }) {
  const { icon: Icon, role, className } = OUTCOME[outcome.kind]
  return (
    <p id="submit-outcome" role={role} className={cn('flex items-start gap-1.5 text-sm', className)}>
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      {outcome.message}
    </p>
  )
}

/** Re-runs a Linked Collection from its playlist. */
function UpdateButton({ collection, onUpdated }: { collection: string; onUpdated: () => void }) {
  const [working, setWorking] = useState(false)

  async function update() {
    setWorking(true)
    try {
      const { notice } = await updateCollection(collection)
      if (notice) toast.info(notice)
      onUpdated()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    } finally {
      setWorking(false)
    }
  }

  return (
    <Button
      variant="outline"
      size="sm"
      className="w-24"
      title={`Download what ${collection} is missing from its playlist`}
      disabled={working}
      onClick={() => void update()}
    >
      <RefreshCw className={working ? 'animate-spin' : undefined} aria-hidden />
      {working ? 'Updating…' : 'Update'}
    </Button>
  )
}

function CollectionList({
  collections,
  onUpdated,
}: {
  collections: Collection[]
  onUpdated: () => void
}) {
  if (collections.length === 0) {
    return <p className="text-sm text-muted-foreground">No Collections yet.</p>
  }
  return (
    <ul className="divide-y">
      {collections.map((collection) => (
        <li key={collection.name} className="flex items-center gap-2">
          <Link
            to={`/collections/${encodeURIComponent(collection.name)}`}
            // Reaches into the card's padding, so its text lines up with the card's.
            className="-ml-2 flex min-w-0 flex-1 items-center gap-3 rounded-md px-2 py-2.5 transition-colors hover:bg-muted"
          >
            <span className="min-w-0 flex-1 truncate font-medium">{collection.name}</span>
            <span className="shrink-0 text-sm text-muted-foreground">
              {countLabel(collection.video_count)}
            </span>
            <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          </Link>
          {/* Only a Linked Collection has a playlist to update from; the rest keep the column. */}
          {collection.kind === 'linked' ? (
            <UpdateButton collection={collection.name} onUpdated={onUpdated} />
          ) : (
            <span className="w-24 shrink-0" aria-hidden />
          )}
        </li>
      ))}
    </ul>
  )
}

export function LibraryPage() {
  const [collections, reload] = useRefreshing(getCollections)
  const { libraryChanges } = useJobs()
  // Jobs add Collections and videos.
  useEffect(() => {
    if (libraryChanges > 0) reload()
  }, [libraryChanges, reload])

  return (
    <div className="flex flex-col gap-6">
      <SubmitCard onSubmitted={reload} />
      <JobsPanel />
      <Card className="w-full">
        <CardHeader>
          <CardTitle>Library</CardTitle>
          <CardDescription>Collections in your library root.</CardDescription>
        </CardHeader>
        <CardContent>
          {collections.state === 'loading' ? (
            <p className="text-sm text-muted-foreground">Loading Collections…</p>
          ) : collections.state === 'failed' ? (
            <p role="alert" className="text-sm text-destructive">
              Could not load Collections: {collections.message}
            </p>
          ) : (
            <CollectionList collections={collections.value} onUpdated={reload} />
          )}
        </CardContent>
      </Card>
    </div>
  )
}
