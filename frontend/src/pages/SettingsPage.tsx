import { useEffect, useState, type FormEvent } from 'react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
} from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import {
  ApiError,
  MAX_RESOLUTIONS,
  getSettings,
  updateSettings,
  type MaxResolution,
  type Settings,
} from '@/lib/api'

type CountField = 'concurrent_downloads' | 'connections_per_video' | 'transcription_workers'

/** The form keeps counts as typed text; the server is the one place that validates them. */
type Draft = Omit<Settings, CountField> & Record<CountField, string>

function toDraft(settings: Settings): Draft {
  return {
    ...settings,
    concurrent_downloads: String(settings.concurrent_downloads),
    connections_per_video: String(settings.connections_per_video),
    transcription_workers: String(settings.transcription_workers),
  }
}

function fromDraft(draft: Draft): Settings {
  return {
    ...draft,
    concurrent_downloads: Number(draft.concurrent_downloads),
    connections_per_video: Number(draft.connections_per_video),
    transcription_workers: Number(draft.transcription_workers),
  }
}

const COUNT_FIELDS: { field: CountField; label: string; description: string }[] = [
  {
    field: 'concurrent_downloads',
    label: 'Concurrent downloads',
    description: 'How many videos download at the same time.',
  },
  {
    field: 'connections_per_video',
    label: 'Connections per video',
    description: 'How many connections each download is split across.',
  },
  {
    field: 'transcription_workers',
    label: 'Transcription workers',
    description:
      'How many videos are transcribed at the same time. Each worker keeps its own copy of the speech model, about 3 GB of memory.',
  },
]

export function SettingsPage() {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<string, string>>>({})
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    getSettings()
      .then((settings) => setDraft(toDraft(settings)))
      .catch((error: unknown) =>
        setLoadError(error instanceof Error ? error.message : String(error)),
      )
  }, [])

  function change<K extends keyof Draft>(field: K, value: Draft[K]) {
    setDraft((current) => (current ? { ...current, [field]: value } : current))
    setFieldErrors(({ [field]: _cleared, ...rest }) => rest)
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!draft) return
    setSaving(true)
    try {
      const saved = await updateSettings(fromDraft(draft))
      setDraft(toDraft(saved))
      setFieldErrors({})
      toast.success('Settings saved')
    } catch (error) {
      if (error instanceof ApiError && Object.keys(error.fields).length > 0) {
        setFieldErrors(error.fields)
      } else {
        toast.error(error instanceof Error ? error.message : String(error))
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card className="w-full">
      <CardHeader>
        <CardTitle>Settings</CardTitle>
        <CardDescription>Changes to concurrency apply to new work.</CardDescription>
      </CardHeader>
      <CardContent>
        {loadError ? (
          <p role="alert" className="text-sm text-destructive">
            Could not load settings: {loadError}
          </p>
        ) : !draft ? (
          <p className="text-sm text-muted-foreground">Loading settings…</p>
        ) : (
          <form onSubmit={save} noValidate>
            <FieldGroup>
              <Field data-invalid={Boolean(fieldErrors.library_root)}>
                <FieldLabel htmlFor="library_root">Library root</FieldLabel>
                <Input
                  id="library_root"
                  value={draft.library_root}
                  aria-invalid={Boolean(fieldErrors.library_root)}
                  spellCheck={false}
                  onChange={(event) => change('library_root', event.target.value)}
                />
                <FieldDescription>
                  The folder that holds your Collections. Changing it leaves existing files where
                  they are.
                </FieldDescription>
                <FieldError className="first-letter:uppercase">{fieldErrors.library_root}</FieldError>
              </Field>

              <Field data-invalid={Boolean(fieldErrors.max_resolution)}>
                <FieldLabel htmlFor="max_resolution">Maximum resolution</FieldLabel>
                <Select
                  value={String(draft.max_resolution)}
                  onValueChange={(value) => change('max_resolution', Number(value) as MaxResolution)}
                >
                  <SelectTrigger id="max_resolution" className="w-40!">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {MAX_RESOLUTIONS.map((resolution) => (
                      <SelectItem key={resolution} value={String(resolution)}>
                        {resolution}p
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FieldError className="first-letter:uppercase">{fieldErrors.max_resolution}</FieldError>
              </Field>

              <Field orientation="horizontal" data-invalid={Boolean(fieldErrors.use_youtube_subtitles)}>
                <FieldContent>
                  <FieldLabel htmlFor="use_youtube_subtitles">Use YouTube subtitles</FieldLabel>
                  <FieldDescription>
                    Use a YouTube subtitle track in the video's language when one exists. Turn off
                    to always recognise speech locally.
                  </FieldDescription>
                  <FieldError className="first-letter:uppercase">{fieldErrors.use_youtube_subtitles}</FieldError>
                </FieldContent>
                <Switch
                  id="use_youtube_subtitles"
                  checked={draft.use_youtube_subtitles}
                  onCheckedChange={(checked) => change('use_youtube_subtitles', checked)}
                />
              </Field>

              {COUNT_FIELDS.map(({ field, label, description }) => (
                <Field key={field} data-invalid={Boolean(fieldErrors[field])}>
                  <FieldLabel htmlFor={field}>{label}</FieldLabel>
                  <Input
                    id={field}
                    type="number"
                    inputMode="numeric"
                    min={1}
                    step={1}
                    className="w-40!"
                    value={draft[field]}
                    aria-invalid={Boolean(fieldErrors[field])}
                    onChange={(event) => change(field, event.target.value)}
                  />
                  <FieldDescription>{description}</FieldDescription>
                  <FieldError className="first-letter:uppercase">{fieldErrors[field]}</FieldError>
                </Field>
              ))}

              <Field orientation="horizontal">
                <Button type="submit" disabled={saving}>
                  {saving ? 'Saving…' : 'Save settings'}
                </Button>
              </Field>
            </FieldGroup>
          </form>
        )}
      </CardContent>
    </Card>
  )
}
