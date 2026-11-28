# YouTube Downloader

A personal tool that downloads YouTube videos and playlists, produces subtitles for them, and lets the owner browse and open them from a local web dashboard.

## Language

### Library

**Collection**:
A folder of videos under the library root: Singles, a Linked Collection, or an Unlinked Collection.
_Avoid_: Folder, playlist (when referring to the local copy)

**Singles**:
The one shared Collection for videos submitted on their own rather than as part of a playlist.
_Avoid_: Misc, downloads folder

**Linked Collection**:
A Collection that came from a YouTube playlist and remembers it, so it can be updated from that playlist.
_Avoid_: Playlist, playlist folder

**Unlinked Collection**:
A Collection with no YouTube playlist behind it, such as a folder the owner made in Finder.
_Avoid_: Folder, manual playlist

**Transcript**:
The subtitles for one video, kept next to it in the Collection, either taken from a Subtitle track or recognized by the speech model.
_Avoid_: Caption, subtitle file, SRT

### YouTube

**Video source**:
YouTube as the tool sees it: where a submitted URL is resolved, and where videos and their Subtitle tracks are fetched from.
_Avoid_: Downloader, yt-dlp, YouTube API

**Playlist**:
An ordered list of videos on YouTube. Its local copy is a Linked Collection.
_Avoid_: Course, series

**Subtitle track**:
Subtitles YouTube offers for a video in one language, uploaded by the creator or generated automatically. A Transcript may be made from one, but the track itself stays on YouTube.
_Avoid_: Transcript, caption, subtitle file

### Work

**Job**:
The work triggered by submitting one URL: resolving it to videos, then downloading and transcribing each of them.
_Avoid_: Task, request, download

**Transcription worker**:
A process that runs the speech model, loading it once and reusing it for one video after another. The Settings say how many run at once.
_Avoid_: Transcriber (the speech model itself), thread
