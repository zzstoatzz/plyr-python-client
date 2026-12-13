"""Public WAV publication via an artist's own AT Protocol session and Next XRPC."""

import base64
import hashlib
import io
import re
import secrets
import time
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx
from atproto import Client, models
from atproto_client.exceptions import AtProtocolError

COLLECTION = "fm.plyr.track"
XRPC = "https://api.next.plyr.fm/xrpc/fm.plyr.unspecced."


def _tid() -> str:
    value = ((time.time_ns() // 1000) << 10) | secrets.randbits(10)
    alphabet = "234567abcdefghijklmnopqrstuvwxyz"
    return "".join(alphabet[(value >> shift) & 31] for shift in range(60, -1, -5))


def _cid(audio: bytes) -> str:
    raw = b"\x01\x55\x12\x20" + hashlib.sha256(audio).digest()
    return "b" + base64.b32encode(raw).decode().lower().rstrip("=")


@dataclass(frozen=True)
class Release:
    """Save this reservation before sending. Reuse it for every retry."""

    did: str
    rkey: str
    created_at: str
    title: str
    artist: str
    description: str
    tags: tuple[str, ...]
    duration: int
    audio_cid: str
    size: int

    @property
    def uri(self) -> str:
        return f"at://{self.did}/{COLLECTION}/{self.rkey}"

    def record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "$type": COLLECTION,
            "title": self.title,
            "artist": self.artist,
            "createdAt": self.created_at,
            "fileType": "wav",
            "duration": self.duration,
            "audioBlob": {
                "$type": "blob",
                "ref": {"$link": self.audio_cid},
                "size": self.size,
                "mimeType": "audio/wav",
            },
        }
        if self.description:
            record["description"] = self.description
        if self.tags:
            record["tags"] = list(self.tags)
        return record


def prepare_wav(
    audio: bytes,
    *,
    did: str,
    title: str,
    artist: str,
    description: str = "",
    tags: tuple[str, ...] = (),
) -> Release:
    """Prepare a public track without sending bytes or accessing credentials."""
    if (
        not re.fullmatch(r"did:[a-z]+:[a-zA-Z0-9._:%-]+", did)
        or not title.strip()
        or not artist.strip()
    ):
        raise ValueError("Expected artist DID, title and artist name")
    if len(audio) > 104_857_600:
        raise ValueError("Audio exceeds Next's upload limit")
    with wave.open(io.BytesIO(audio), "rb") as stream:
        frames = stream.getnframes()
        if (
            not frames
            or len(stream.readframes(frames))
            != frames * stream.getnchannels() * stream.getsampwidth()
        ):
            raise ValueError("Empty or incomplete WAV")
        duration = max(1, int(frames / stream.getframerate() + 0.5))
    cleaned = (" ".join(t.lower().split()).strip(" -") for t in tags)
    unique = tuple(dict.fromkeys(t for t in cleaned if t))
    if len(unique) > 20 or any("\0" in t or len(t.encode()) > 50 for t in unique):
        raise ValueError("Invalid track tags")
    now = (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
    return Release(
        did,
        _tid(),
        now,
        title.strip(),
        artist.strip(),
        description.strip(),
        unique,
        duration,
        _cid(audio),
        len(audio),
    )


class Unconfirmed(RuntimeError):
    """Check the same URI before retrying. Never allocate a second key."""


def confirm(client: "Client", release: Release) -> str:
    """Read the exact record back from the PDS and return its CID."""

    params = models.ComAtprotoRepoGetRecord.Params(
        repo=release.did, collection=COLLECTION, rkey=release.rkey
    )
    result = client.invoke_query("com.atproto.repo.getRecord", params=params).content
    if (
        not isinstance(result, dict)
        or result.get("uri") != release.uri
        or not result.get("cid")
        or result.get("value") != release.record()
    ):
        raise Unconfirmed(f"No matching record at {release.uri}")
    return str(result["cid"])


def publish_public_wav(client: "Client", release: Release, audio: bytes) -> str:
    """Upload and create only. The caller must authorize this public release first."""
    if _cid(audio) != release.audio_cid or len(audio) != release.size:
        raise ValueError("Audio has changed since preparation")
    if client.com.atproto.server.get_session().did != release.did:
        raise ValueError("The signed-in artist does not match the release")
    uploaded = client.invoke_procedure(
        "com.atproto.repo.uploadBlob", content=audio, input_encoding="audio/wav"
    ).content
    record = release.record()
    if not isinstance(uploaded, dict) or uploaded.get("blob") != record["audioBlob"]:
        raise ValueError("PDS returned a different blob")
    try:
        client.com.atproto.repo.create_record(
            {
                "repo": release.did,
                "collection": COLLECTION,
                "rkey": release.rkey,
                "record": record,
            }
        )
    except (AtProtocolError, ValueError, httpx.HTTPError) as exc:
        try:
            return confirm(client, release)
        except (AtProtocolError, Unconfirmed, ValueError, httpx.HTTPError) as check:
            raise Unconfirmed(
                f"Check {release.uri} before retrying ({type(check).__name__})"
            ) from exc
    return confirm(client, release)


def projection(uri: str, cid: str) -> dict[str, Any]:
    """Check indexing and playback for this exact record, without artist credentials."""
    if not cid or not re.fullmatch(r"at://did:[^/]+/fm\.plyr\.track/[^/]+", uri):
        raise ValueError("Expected a track URI and record CID")

    def get(method: str, **params: str) -> dict[str, Any]:
        return (
            httpx.get(XRPC + method, params={"uri": uri, **params}, timeout=15)
            .raise_for_status()
            .json()
        )

    result = get("awaitRecord", cid=cid, timeoutMs="10000")
    if result.get("uri") != uri or result.get("cid") != cid:
        raise Unconfirmed("Index response does not match this version")
    if result["status"] == "indexed":
        for method in ("getTrack", "getPlayback"):
            view = get(method)
            if view["record"]["uri"] != uri or view["record"]["cid"] != cid:
                raise Unconfirmed("Track version changed during verification")
        result["playback"] = view["availability"]["status"]
    return result
