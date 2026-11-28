# The file name identifies a video; the YouTube id rides along

Within a Collection, the Library and the HTTP API identify a video by its file name, not by its YouTube id. The file system is the source of truth: the owner can add, rename or delete videos in Finder, and a video added by hand has no YouTube id at all, so only the file name works for every listed video. Listings also report the YouTube id whenever the metadata knows it, so Jobs, retries and live progress (which are about YouTube videos) can be matched to the listed files.

## Considered Options

- **YouTube id as the identifier**: stable across renames, but undefined for videos added in Finder, and it would make the metadata, not the files, decide what exists.
- **A generated local id stored in the metadata**: another identity to keep in sync with Finder, for no gain over the file name.

## Consequences

Renaming a file in Finder changes its identifier, and anything the dashboard held on to by the old name stops resolving until it re-lists. The API never accepts a path from the client: the identifier is matched against the listing.
