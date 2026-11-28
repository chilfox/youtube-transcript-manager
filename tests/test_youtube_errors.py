"""The real Video source's failures, as the user reads them: yt-dlp's errors become a
reason that says whether the video is out of reach or the problem is temporary.

These check the adapter's translation of the messages yt-dlp is known to raise, which
the fake Video source cannot exercise: a recorded exception to testing only at the HTTP
seam (docs/adr/0006)."""

from __future__ import annotations

import pytest
from yt_dlp.networking.exceptions import TransportError
from yt_dlp.utils import DownloadError, ExtractorError

from youtube_transcript_manager.youtube import video_source_error


def _download_error(message: str, cause: Exception | None = None) -> DownloadError:
    extractor_error = ExtractorError(message, expected=cause is None, cause=cause)
    return DownloadError(
        f"ERROR: [youtube] aaaaaaaaaaa: {message}",
        (type(extractor_error), extractor_error, None),
    )


@pytest.mark.parametrize(
    ("message", "reason", "kind"),
    [
        (
            "Private video. Sign in if you've been granted access to this video",
            "This video is private.",
            "unavailable",
        ),
        (
            "Join this channel to get access to members-only content like this video, and "
            "other exclusive perks.",
            "This video is for channel members only.",
            "unavailable",
        ),
        (
            "This video is available to this channel's members on level: Tier 1",
            "This video is for channel members only.",
            "unavailable",
        ),
        (
            "Sign in to confirm your age. This video may be inappropriate for some users.",
            "This video is age-restricted, so it needs a signed-in YouTube account.",
            "unavailable",
        ),
        (
            "Video unavailable. This video has been removed by the uploader",
            "This video has been removed or is unavailable.",
            "unavailable",
        ),
        (
            "Video unavailable. This video is no longer available because the YouTube "
            "account associated with this video has been terminated.",
            "This video has been removed or is unavailable.",
            "unavailable",
        ),
        (
            "This video is unavailable",
            "This video has been removed or is unavailable.",
            "unavailable",
        ),
        (
            "The playlist does not exist.",
            "This playlist does not exist or is private.",
            "unavailable",
        ),
        (
            "This playlist is private",
            "This playlist does not exist or is private.",
            "unavailable",
        ),
        (
            "The uploader has not made this video available in your country",
            "This video is not available in your country.",
            "unavailable",
        ),
        (
            "This live event will begin in 3 hours.",
            "This live stream or premiere has not started yet.",
            "unavailable",
        ),
        (
            # YouTube writes it with a curly apostrophe.
            "Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies "  # noqa: RUF001
            "for the authentication.",
            "YouTube asked to confirm this is not a bot, as it does after many requests. "
            "Try again later.",
            "temporary",
        ),
        (
            "This content isn't available, try again later.",
            "YouTube is limiting requests. Try again later.",
            "temporary",
        ),
        (
            "Unable to download API page: HTTP Error 429: Too Many Requests",
            "YouTube is limiting requests. Try again later.",
            "temporary",
        ),
        (
            "Requested format is not available. Use --list-formats for a list of available formats",
            "Requested format is not available. Use --list-formats for a list of available formats",
            "error",
        ),
    ],
)
def test_a_youtube_error_reads_as_a_reason_of_its_kind(
    message: str, reason: str, kind: str
) -> None:
    error = video_source_error(_download_error(message))

    assert (str(error), error.kind) == (reason, kind)


def test_a_network_error_is_temporary() -> None:
    cause = TransportError("[Errno 8] nodename nor servname provided, or not known")

    error = video_source_error(
        _download_error("Unable to download webpage: <urlopen error [Errno 8]>", cause)
    )

    assert (str(error), error.kind) == (
        "Could not reach YouTube (a network problem). Try again later.",
        "temporary",
    )
