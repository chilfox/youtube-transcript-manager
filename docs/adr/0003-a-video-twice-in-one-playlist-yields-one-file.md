# A video listed twice in one playlist yields one file, at its first position

YouTube playlists may contain the same video more than once. The Linked Collection gets one file for it, named with the position of its first occurrence; later occurrences are dropped when the playlist is turned into a Job. Within a Collection, a YouTube id maps to at most one file, which is what lets re-submitting skip videos that are already present.

## Considered Options

- **One file per occurrence**: mirrors the playlist exactly, but downloads and transcribes the same video twice, and breaks the "one id, one file" rule that updating and retrying rely on.
- **Keep the last position**: the first occurrence is where a viewer meets the video in course order.
