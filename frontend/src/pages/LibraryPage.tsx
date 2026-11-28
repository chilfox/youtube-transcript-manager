import { ChevronRight } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { getCollections, submitUrl, type Collection } from '@/lib/api'
import { useRefreshing } from '@/lib/useRefreshing'

function countLabel(count: number): string {
  return count === 1 ? '1 video' : `${count} videos`
}

function SubmitCard({ onSubmitted }: { onSubmitted: () => void }) {
  const [url, setUrl] = useState('')
  const [working, setWorking] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!url.trim()) return
    setWorking(true)
    try {
      const job = await submitUrl(url)
      for (const video of job.videos) {
        if (video.status === 'done') {
          toast.success(`“${video.title}” is in ${video.collection}`)
        } else {
          toast.error(`“${video.title}” failed: ${video.error ?? 'unknown error'}`)
        }
      }
      if (job.videos.every((video) => video.status === 'done')) setUrl('')
      onSubmitted()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    } finally {
      setWorking(false)
    }
  }

  return (
    <Card className="w-full">
      <CardHeader>
        <CardTitle>Add a video</CardTitle>
        <CardDescription>Paste a YouTube video URL to download it into Singles.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="flex gap-2">
          <Input
            aria-label="YouTube URL"
            placeholder="https://www.youtube.com/watch?v=…"
            value={url}
            spellCheck={false}
            disabled={working}
            onChange={(event) => setUrl(event.target.value)}
          />
          <Button type="submit" disabled={working || !url.trim()}>
            {working ? 'Downloading…' : 'Download'}
          </Button>
        </form>
      </CardContent>
    </Card>
  )
}

function CollectionList({ collections }: { collections: Collection[] }) {
  if (collections.length === 0) {
    return <p className="text-sm text-muted-foreground">No Collections yet.</p>
  }
  return (
    <ul className="-mx-2 divide-y">
      {collections.map((collection) => (
        <li key={collection.name}>
          <Link
            to={`/collections/${encodeURIComponent(collection.name)}`}
            className="flex items-center gap-3 rounded-md px-2 py-2.5 transition-colors hover:bg-muted"
          >
            <span className="min-w-0 flex-1 truncate font-medium">{collection.name}</span>
            <span className="shrink-0 text-sm text-muted-foreground">
              {countLabel(collection.video_count)}
            </span>
            <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          </Link>
        </li>
      ))}
    </ul>
  )
}

export function LibraryPage() {
  const [collections, reload] = useRefreshing(getCollections)

  return (
    <div className="flex flex-col gap-6">
      <SubmitCard onSubmitted={reload} />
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
            <CollectionList collections={collections.value} />
          )}
        </CardContent>
      </Card>
    </div>
  )
}
