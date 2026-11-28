# YouTube Transcript Manager

A personal tool for macOS on Apple Silicon. It downloads YouTube playlists and videos into
**Collections** under a library folder, produces a **Transcript** (`.srt`) for each video, and
lets you browse and open them from a dashboard on `http://127.0.0.1:8765`.

## Setup

Requirements: [uv](https://docs.astral.sh/uv/), Node.js managed with
[fnm](https://github.com/Schniz/fnm) plus [pnpm](https://pnpm.io/), and
[ffmpeg](https://ffmpeg.org/) plus [Deno](https://deno.com/) on the `PATH`
(`brew install ffmpeg deno`). ffmpeg merges and converts downloads; yt-dlp runs its YouTube
challenge solver on Deno.

```sh
# Backend (Python and its dependencies, pinned by uv.lock)
uv sync

# Frontend (Node version from frontend/.node-version)
fnm use --install-if-missing
pnpm --dir frontend install
pnpm --dir frontend build
```

Rebuild the frontend (`pnpm --dir frontend build`) after pulling frontend changes.

## Start

From the project folder:

```sh
uv run ytm
```

This starts the server on `127.0.0.1:8765` (localhost only) and opens the dashboard in your
default browser. Pass `--no-browser` to skip opening the browser.

Settings are saved to `settings.json` in the project folder (gitignored). On first launch they
default to a library root of `~/Movies/YouTube Transcript Manager`, 720p, YouTube subtitles on,
3 concurrent downloads, 4 connections per video and 1 transcription worker.

## Library layout

Each Collection is a folder under the library root. Videos submitted on their own go to
`Singles`, named by their title. Characters that file names can't contain are replaced with
full-width lookalikes (`:` becomes `：`), and two videos with the same title get distinct names
(`Title.mp4`, `Title (2).mp4`).

A playlist URL (or a watch URL with `list=`) downloads the whole playlist into a Collection
named after it, with each video numbered by its playlist position (`001 - Title.mp4`) so they
sort in course order; positions past 999 keep all their digits (`1000 - Title.mp4`), which
Finder still sorts correctly. A video listed twice in a playlist is downloaded once, at its
first position. The Collection remembers its playlist, so it is found again even if the
playlist or the folder is renamed. Submitting the playlist again, or pressing **Update** next
to the Collection in the dashboard, downloads only the videos that are missing and
transcribes those without a Transcript. Each Collection keeps its metadata in a hidden
`.ytm-collection.json` (see `docs/adr/0004-collection-metadata-format.md`); unfinished downloads live in a hidden `.partial` folder and only appear
once complete. Videos and Collections you add or remove in Finder show up in the dashboard.

## Jobs

Each URL you submit (or each **Update**) becomes a Job, listed in the dashboard's Jobs panel
with every video's status: queued, downloading with its percentage, waiting to transcribe,
transcribing, done or failed (with the reason). The panel updates live as the work goes on.

Only YouTube video and playlist URLs are accepted (watch, `youtu.be`, Shorts and playlist
links); anything else, such as a channel or a search, is rejected at once with a message.
If YouTube cannot be asked what a URL points to for now (a network error, or YouTube
limiting requests), the dashboard says so and offers to try again; a playlist or video that
does not exist or is private is rejected like an unsupported URL.
Submitting the URL of a Job that is still running (in any of its forms, or pressing
**Update** on its Collection) starts nothing new: the dashboard says the Job is already in
progress.

A video that cannot be downloaded or transcribed fails on its own; the rest of its Job
carries on. Its reason says whether the video is out of reach (private, members-only,
age-restricted, removed, not available in your country) or the problem is temporary (a
network error, or YouTube limiting requests or asking to confirm you are not a bot). Press
**Retry** next to a failed video to work on it again; a retried video ends up exactly as if
it had succeeded the first time.

Jobs are not kept across restarts, but nothing is lost: on startup the tool removes what
interrupted downloads left behind and transcribes every video in the library that has no
Transcript (including videos added in Finder), one Job per Collection. These videos only
wait for their Transcripts, so they never hold up downloads you submit meanwhile.

A Job keeps working in the library root it started in. If you change the root while it runs
(or retry one of its videos later), its videos still go to its Collection under the old root,
and the Jobs panel names that root.

Jobs run in the background and share the same workers, first come first served. Up to
"concurrent downloads" videos download at once, each split across "connections per video"
connections. As soon as a video is downloaded it moves on to transcription, so later videos
keep downloading meanwhile. Looking up a video's YouTube subtitle track takes no download
slot either (at most two lookups run at once). Up to "transcription workers" videos are
transcribed at once; each worker is a separate process that loads the speech model (about
3 GB of memory) once and keeps it for the next video, so raise this only if you have the
memory. Lowering it stops each surplus worker as soon as it finishes its video. A worker that crashes, or gives no result
for longer than the video's own duration plus 10 minutes (Breeze normally needs about a
sixteenth of it), fails that video and is replaced by a fresh one. Changed settings apply
to work that starts afterwards; nothing needs a restart.

## Transcripts

After a video is downloaded, its speech is recognised locally with
[Breeze-ASR-25](https://huggingface.co/eoleedi/Breeze-ASR-25-mlx) through mlx-whisper and
converted to Traditional Chinese with Taiwanese phrasing (OpenCC `s2twp`). The Transcript is
saved next to the video with the same name (`Title.srt` beside `Title.mp4`), so VLC and IINA load
it automatically. A video whose Transcript failed is transcribed again when you resubmit it.

With "Use YouTube subtitles" on (the default), a YouTube subtitle track in the video's own
language, uploaded or auto-generated, becomes the Transcript instead and the speech model is
skipped. Uploaded tracks are preferred. When YouTube does not report the video's language, it
is treated as Chinese. Chinese tracks are converted with OpenCC `s2twp` too. Without a matching
track, or if it cannot be fetched, the speech model runs. The dashboard shows each Transcript's
source.

The model (about 3 GB) is downloaded into the Hugging Face cache (`~/.cache/huggingface`) the
first time a video is transcribed. If that download stalls, Hugging Face's Xet transfer is the
usual cause: stop the tool and start it with Xet disabled once, until the model is in the cache:

```sh
HF_HUB_DISABLE_XET=1 uv run ytm
```

## Upgrading yt-dlp

When YouTube changes and downloads start failing, upgrade yt-dlp (and its challenge solver):

```sh
uv lock --upgrade-package yt-dlp --upgrade-package yt-dlp-ejs && uv sync
```

## Development

```sh
uv run playwright install chromium   # once: the browser for the dashboard smoke test

uv run pytest                 # backend tests (HTTP API with fake adapters) and a browser
                              # smoke test of the built dashboard (skipped if not built)
uv run pytest --integration   # also run opt-in tests against real yt-dlp / mlx-whisper
uv run ruff check . && uv run ruff format --check .
uv run mypy

pnpm --dir frontend lint
pnpm --dir frontend typecheck
pnpm --dir frontend dev       # Vite dev server; proxies /api to a running `uv run ytm`
```

Files under `frontend/src/components/ui/` are generated by shadcn/ui
(`pnpm dlx shadcn@latest add <component>`); don't edit them by hand.
