import { Captions, CaptionsOff, ChevronLeft, Play } from 'lucide-react'
import { useCallback, useEffect } from 'react'
import { Link, useParams } from 'react-router'
import { toast } from 'sonner'

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { getVideos, openVideo, type TranscriptSource, type Video } from '@/lib/api'
import { useJobs } from '@/lib/jobs'
import { useRefreshing } from '@/lib/useRefreshing'

const ADDED = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

const SOURCE_LABELS: Record<TranscriptSource, string> = {
  speech_model: 'Speech model',
  youtube: 'YouTube',
}

/** Whether the video has a Transcript and, when known, where it came from. */
function TranscriptStatus({ video }: { video: Video }) {
  if (!video.has_transcript) {
    return (
      <span className="flex w-36 shrink-0 items-center gap-1.5 text-sm text-muted-foreground">
        <CaptionsOff className="size-4 shrink-0" aria-hidden />
        No transcript
      </span>
    )
  }
  // A Transcript added in Finder has no known source.
  const label =
    video.transcript_source === null ? 'Transcript' : SOURCE_LABELS[video.transcript_source]
  return (
    <span
      title={`Transcript: ${label}`}
      className="flex w-36 shrink-0 items-center gap-1.5 text-sm text-muted-foreground"
    >
      <Captions className="size-4 shrink-0 text-foreground" aria-hidden />
      <span className="truncate">{label}</span>
    </span>
  )
}

function VideoList({ collection, videos }: { collection: string; videos: Video[] }) {
  if (videos.length === 0) {
    return <p className="text-sm text-muted-foreground">No videos in this Collection.</p>
  }

  async function open(video: Video) {
    try {
      await openVideo(collection, video.file)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    }
  }

  return (
    <ul className="-mx-2 divide-y">
      {videos.map((video) => (
        <li key={video.file}>
          <button
            type="button"
            title={`Open ${video.file}`}
            onClick={() => void open(video)}
            className="group flex w-full items-center gap-3 rounded-md px-2 py-2.5 text-left transition-colors hover:bg-muted"
          >
            {video.index !== null && (
              <span className="w-8 shrink-0 text-sm tabular-nums text-muted-foreground">
                {video.index}
              </span>
            )}
            <span className="min-w-0 flex-1 truncate">{video.title}</span>
            <TranscriptStatus video={video} />
            <span className="w-44 shrink-0 text-right text-sm tabular-nums text-muted-foreground">
              {ADDED.format(new Date(video.added_at))}
            </span>
            <Play
              className="size-4 shrink-0 text-muted-foreground group-hover:text-foreground"
              aria-hidden
            />
          </button>
        </li>
      ))}
    </ul>
  )
}

export function CollectionPage() {
  const { name = '' } = useParams()
  const load = useCallback(() => getVideos(name), [name])
  const [videos, reload] = useRefreshing(load)
  const { libraryChanges } = useJobs()
  // Videos appear here as Jobs bring them in.
  useEffect(() => {
    if (libraryChanges > 0) reload()
  }, [libraryChanges, reload])

  return (
    <div className="flex flex-col gap-4">
      <Link
        to="/"
        className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden />
        Library
      </Link>
      <Card className="w-full">
        <CardHeader>
          <CardTitle className="truncate">{name}</CardTitle>
          <CardDescription>Click a video to open it in your default player.</CardDescription>
        </CardHeader>
        <CardContent>
          {videos.state === 'loading' ? (
            <p className="text-sm text-muted-foreground">Loading videos…</p>
          ) : videos.state === 'failed' ? (
            <p role="alert" className="text-sm text-destructive">
              Could not load videos: {videos.message}
            </p>
          ) : (
            <VideoList collection={name} videos={videos.value} />
          )}
        </CardContent>
      </Card>
    </div>
  )
}
