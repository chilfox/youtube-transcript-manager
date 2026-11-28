# Resolving a URL and probing a video are separate Video source calls

The Video source's `resolve()` turns a URL into one video or a playlist with its entries (id, title, position) and nothing more. Per-video details (the video's language and its Subtitle tracks) come from `probe()` or from the result of `download()`. Resolving a playlist uses yt-dlp's flat extraction, which lists every entry in one request but does not include language or Subtitle tracks. Getting those during `resolve()` would cost one full extraction per video before the Job could start, and YouTube rate-limits bursts of such requests. Doing it per video, inside the pipeline, spreads the requests out and lets one unavailable video fail on its own.

## Consequences

`VideoEntry` carries only what a flat listing provides. Code that needs a video's language calls `probe()`, or uses `DownloadedVideo.details`, which comes from the same extraction as the download, so no second request is made.
