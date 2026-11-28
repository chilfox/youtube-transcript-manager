# Collection metadata: versioned, forward compatible, and never the source of truth for what exists

Each Collection keeps a hidden `.ytm-collection.json` recording what files cannot say: the YouTube playlist it came from (`playlist`: id, title, URL; null for Singles) and, per downloaded video, its YouTube id, title, URL, playlist position, file name, download time and Transcript source. The document lives in the owner's library, so it outlives any one version of the tool: later versions must be able to read it, and earlier ones must not damage it.

- **Kind is derived, not stored.** A Collection is Singles by its name, Linked when its metadata has a `playlist`, and Unlinked otherwise. A stored kind could disagree with those facts.
- **Files win.** Videos and Transcripts are listed from the folder; the metadata only annotates them. A Transcript source is reported only while the `.srt` exists.
- **`format` versioning.** `format` is bumped only on incompatible changes, together with a migration. A document whose `format` is higher than this version knows was written by a newer tool. It is ignored when listing (its videos show without YouTube facts) and never overwritten: adding a video to that Collection fails with a reason instead of downgrading the document.
- **Unknown fields are preserved.** Fields this version does not know, at the top level, in `playlist` or in a video record, are written back unchanged, so additive changes need no `format` bump.
- **Unreadable documents are set aside** as `.ytm-collection.json.unreadable-<UTC time>` before a new one is written, never silently overwritten.
