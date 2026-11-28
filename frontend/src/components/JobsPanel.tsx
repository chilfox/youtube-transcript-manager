import {
  ChevronDown,
  CircleAlert,
  CircleCheck,
  Clock,
  Download,
  Hourglass,
  LoaderCircle,
  RotateCw,
  WifiOff,
} from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'

import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { getSettings, retryVideo, type Job, type JobVideo, type VideoStatus } from '@/lib/api'
import { isFinished, useJobs } from '@/lib/jobs'
import { useRefreshing } from '@/lib/useRefreshing'
import { cn } from '@/lib/utils'

const STATUS: Record<VideoStatus, { label: string; icon: typeof Clock; className: string }> = {
  queued: { label: 'Queued', icon: Clock, className: 'text-muted-foreground' },
  downloading: { label: 'Downloading', icon: Download, className: 'text-foreground' },
  downloaded: {
    label: 'Waiting to transcribe',
    icon: Hourglass,
    className: 'text-muted-foreground',
  },
  transcribing: { label: 'Transcribing', icon: LoaderCircle, className: 'text-foreground' },
  done: { label: 'Done', icon: CircleCheck, className: 'text-emerald-600 dark:text-emerald-500' },
  failed: { label: 'Failed', icon: CircleAlert, className: 'text-destructive' },
}

/** A video's status: an icon and label, with a progress bar while downloading. */
function VideoStatusLabel({ video }: { video: JobVideo }) {
  const { label, icon: Icon, className } = STATUS[video.status]
  if (video.status === 'downloading') {
    const percent = video.progress ?? 0
    return (
      <span className="flex w-44 shrink-0 items-center gap-2 text-sm">
        <Progress value={percent} aria-label={`Downloading ${percent}%`} className="flex-1" />
        <span className="w-9 text-right tabular-nums text-muted-foreground">{percent}%</span>
      </span>
    )
  }
  return (
    <span className={cn('flex w-44 shrink-0 items-center justify-end gap-1.5 text-sm', className)}>
      <span className="truncate">{label}</span>
      <Icon
        className={cn('size-4 shrink-0', video.status === 'transcribing' && 'animate-spin')}
        aria-hidden
      />
    </span>
  )
}

/** Works on a failed video again. */
function RetryButton({ job, position }: { job: Job; position: number }) {
  const [working, setWorking] = useState(false)
  const video = job.videos[position]

  async function retry() {
    setWorking(true)
    try {
      // The video's new state arrives over the Job stream.
      await retryVideo(job.id, position)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    } finally {
      setWorking(false)
    }
  }

  return (
    <Button
      variant="outline"
      size="xs"
      aria-label={`Retry ${video.title}`}
      disabled={working}
      onClick={() => void retry()}
    >
      <RotateCw className={working ? 'animate-spin' : undefined} aria-hidden />
      Retry
    </Button>
  )
}

/** Why a video failed, with a button to try it again. */
function VideoFailure({
  job,
  position,
  className,
}: {
  job: Job
  position: number
  className?: string
}) {
  const video = job.videos[position]
  if (video.status !== 'failed') return null
  return (
    <div className={cn('flex items-center gap-3', className)}>
      <p className="min-w-0 flex-1 text-sm break-words text-destructive">
        {video.error ?? 'Failed for an unknown reason.'}
      </p>
      <RetryButton job={job} position={position} />
    </div>
  )
}

/** One video of a playlist's Job, numbered by its place in the Job. */
function VideoRow({ job, position }: { job: Job; position: number }) {
  const video = job.videos[position]
  return (
    <li className="flex flex-col gap-1 py-2" data-status={video.status}>
      <div className="flex items-center gap-3">
        <span className="w-8 shrink-0 text-sm tabular-nums text-muted-foreground">
          {position + 1}
        </span>
        <span className="min-w-0 flex-1 truncate text-sm" title={video.title}>
          {video.title}
        </span>
        <VideoStatusLabel video={video} />
      </div>
      <VideoFailure job={job} position={position} className="pl-11" />
    </li>
  )
}

function summary(job: Job): string {
  const done = job.videos.filter((video) => video.status === 'done').length
  const failed = job.videos.filter((video) => video.status === 'failed').length
  const total = job.videos.length
  if (total === 0) return 'No videos to download'
  const parts = [`${done} of ${total} done`]
  if (failed > 0) parts.push(`${failed} failed`)
  return parts.join(' · ')
}

/**
 * Where a Job puts its videos. A Job keeps working in the library root it was posted in,
 * so once the root has changed its Collection is named with that root, not linked: the
 * library shown is the new root's.
 */
function JobCollection({ job, libraryRoot }: { job: Job; libraryRoot: string | null }) {
  if (libraryRoot !== null && job.library_root !== libraryRoot) {
    return (
      <span title={`${job.collection} in ${job.library_root}`}>
        {job.collection} in {job.library_root}
      </span>
    )
  }
  return (
    <Link
      to={`/collections/${encodeURIComponent(job.collection)}`}
      className="underline-offset-4 hover:text-foreground hover:underline"
    >
      {job.collection}
    </Link>
  )
}

function JobItem({ job, libraryRoot }: { job: Job; libraryRoot: string | null }) {
  const finished = job.videos.every(isFinished)
  // Open while there is something to watch or retry.
  const [open, setOpen] = useState(!finished || job.videos.some((v) => v.status === 'failed'))
  const settled = job.videos.filter(isFinished).length

  // A video submitted on its own: the Job is that one video.
  if (job.videos.length === 1) {
    const [video] = job.videos
    return (
      <li className="flex flex-col gap-1 py-3" data-job={job.id} data-status={video.status}>
        <div className="flex items-center gap-3">
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="truncate text-sm font-medium" title={video.title}>
              {video.title}
            </span>
            <span className="truncate text-sm text-muted-foreground">
              Into <JobCollection job={job} libraryRoot={libraryRoot} />
            </span>
          </span>
          <VideoStatusLabel video={video} />
        </div>
        <VideoFailure job={job} position={0} />
      </li>
    )
  }

  return (
    <li className="py-3" data-job={job.id}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="-mx-2 flex w-[calc(100%+1rem)] items-center gap-3 rounded-md px-2 py-1 text-left transition-colors hover:bg-muted"
      >
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-sm font-medium">{job.title}</span>
          <span className="text-sm text-muted-foreground">{summary(job)}</span>
        </span>
        {!finished && (
          <Progress
            value={(settled / job.videos.length) * 100}
            aria-label={summary(job)}
            className="w-24 shrink-0"
          />
        )}
        <ChevronDown
          className={cn(
            'size-4 shrink-0 text-muted-foreground transition-transform',
            open && 'rotate-180',
          )}
          aria-hidden
        />
      </button>
      {open && (
        <>
          <ul className="mt-1 max-h-80 divide-y overflow-y-auto">
            {job.videos.map((_, position) => (
              <VideoRow key={position} job={job} position={position} />
            ))}
          </ul>
          <p className="mt-1 text-sm text-muted-foreground">
            Into <JobCollection job={job} libraryRoot={libraryRoot} />
          </p>
        </>
      )}
    </li>
  )
}

/** Every Job since the tool started, newest first, updated live. */
export function JobsPanel() {
  const { jobs, connected, seq } = useJobs()
  const [settings] = useRefreshing(getSettings)
  const libraryRoot = settings.state === 'ready' ? settings.value.library_root : null
  if (jobs.length === 0) return null
  const active = jobs.filter((job) => !job.videos.every(isFinished)).length

  return (
    <Card className="w-full">
      <CardHeader>
        <CardTitle>Jobs</CardTitle>
        <CardDescription>
          {active === 0
            ? 'All Jobs are finished.'
            : active === 1
              ? '1 Job in progress.'
              : `${active} Jobs in progress.`}
        </CardDescription>
        {!connected && seq !== null && (
          <CardAction>
            <span role="status" className="flex items-center gap-1.5 text-sm text-muted-foreground">
              <WifiOff className="size-4" aria-hidden />
              Reconnecting…
            </span>
          </CardAction>
        )}
      </CardHeader>
      <CardContent>
        <ul className="-my-3 divide-y" aria-label="Jobs">
          {[...jobs].reverse().map((job) => (
            <JobItem key={job.id} job={job} libraryRoot={libraryRoot} />
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}
