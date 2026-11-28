# YouTube's error messages are translated, and tested, below the HTTP seam

The spec keeps tests at one seam, the HTTP API with a fake Video source. The real Video source turns yt-dlp's errors into a reason for the user and a failure kind (`unavailable`, `temporary` or `error`) by matching the messages yt-dlp is known to raise, and that translation lives inside the adapter the fake replaces, so no test at the seam can reach it. The opt-in integration tests cannot reach it either: YouTube cannot be made to answer "private video", "members only" or "too many requests" on demand. So `tests/test_youtube_errors.py` is a recorded exception to the single seam: it calls `video_source_error` directly with errors built the way yt-dlp builds them (a `DownloadError` carrying the `ExtractorError`, and a network error as its cause). The seam still checks everything after the translation: that a failure's reason and kind reach the user, for a failed video and for a URL that could not be resolved.

## Considered Options

- **Run the real Video source behind the seam with yt-dlp's `YoutubeDL` patched to raise**: reaches the translation through HTTP, but fakes the internals of a library we do not own, which would break on yt-dlp upgrades that change nothing we rely on, and adds a fourth fake to the three the spec names.
- **Leave the translation untested**: it is the one place a private video is told apart from a network blip, and yt-dlp's wording drifts, so it needs a list of the messages it handles that fails loudly.

## Consequences

When yt-dlp changes a message, add it to the table in `youtube.py` and a row to this test. Nothing else in the adapter is tested this way; the rest is covered by the opt-in integration tests.
