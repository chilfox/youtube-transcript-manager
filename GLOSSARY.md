# YouTube Downloader

A personal tool that downloads YouTube videos and playlists, produces subtitles for them, and lets the owner browse and open them from a local web dashboard.

## Language

**Collection**:
A folder of downloaded videos that came from one YouTube playlist, or the single shared folder for videos downloaded on their own.
_Avoid_: Folder, playlist (when referring to the local copy)

**Transcript**:
The subtitles for one video, either taken from YouTube or recognized by the speech model.
_Avoid_: Caption, subtitle file, SRT

**Job**:
The work triggered by submitting one URL: resolving it to videos, then downloading and transcribing each of them.
_Avoid_: Task, request, download
