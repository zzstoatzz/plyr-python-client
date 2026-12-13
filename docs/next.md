# A public WAV on next.plyr.fm

Install this checkout's plyrfm package with its next extra. The opt-in
`plyrfm.next` module accepts a signed-in synchronous atproto Client.
Never pass the legacy PLYR_TOKEN to Next or the PDS. A public track is
a shared AT Protocol record and may appear in other apps immediately.

1. Call `prepare_wav(audio, did=artist_did, title=title, artist=artist)`
   with WAV bytes and the intended artist's DID from trusted configuration.
   This is local. Keep the returned Release and exact audio in a durable
   private outbox before sending. Use dataclasses.asdict to serialize it
   and restore the tags as a tuple. The reservation binds the destination
   URI, metadata, timestamp and audio CID. Review those together.
2. Only after release authorization, call
   `publish_public_wav(client, release, audio)`. It checks the session DID
   and audio bytes, uploads the blob as audio/wav, checks the returned
   reference, creates fm.plyr.track at the reserved key, and reads it back.
   The return value is the record CID. If the outcome is uncertain, call
   `confirm(client, release)` before retrying. Only retry a confirmed missing
   record with the original reservation. A different record must be reviewed.
3. Call `projection(release.uri, record_cid)`. This sends only public
   identifiers to Next. Pending means check again. Rejected means inspect
   the reason. Indexed and preparing means the audio is still being copied.
   Available is the appview's report. Check actual playback separately.

This first slice uses the PDS ingestion fallback in Next's audio-delivery
implementation. It omits optional streaming pre-delivery. It supports public
PCM WAVs only. Legacy REST methods, the CLI and read-only MCP are unchanged.
Keep publication outside the composer toolset.
