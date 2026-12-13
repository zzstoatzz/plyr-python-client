import io
import json
import wave

import httpx
import pytest
from atproto import Client
from plyrfm.next import Unconfirmed, prepare_wav, projection, publish_public_wav

DID = "did:plc:aaaaaaaaaaaaaaaaaaaaaaaa"
CID = "bafyreiheiw65eenjfzdktrpwhzhn3jsciybdu5qiois24hqgmnrdymxf5u"


def audio():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, 8000, 0, "NONE", ""))
        out.writeframes(bytes(16000))
    return buf.getvalue()


@pytest.mark.parametrize(
    "mode", ["ok", "lost", "conflict", "wrong-account", "wrong-blob"]
)
def test_publish(monkeypatch, mode):
    data = audio()
    release = prepare_wav(
        data, did=DID, title="Song", artist="Artist", tags=(" Ambient ", "AMBIENT")
    )
    assert release.tags == ("ambient",)
    calls = []
    record = {}

    def handle(request):
        method = request.url.path.split(".")[-1]
        calls.append(method)
        if method == "getSession":
            return httpx.Response(
                200,
                json={
                    "did": DID
                    if mode != "wrong-account"
                    else "did:plc:bbbbbbbbbbbbbbbbbbbbbbbb",
                    "handle": "artist.test",
                },
            )
        if method == "uploadBlob":
            assert (
                request.content == data
                and request.headers["content-type"] == "audio/wav"
            )
            return httpx.Response(
                200,
                json={
                    "blob": release.record()["audioBlob"]
                    if mode != "wrong-blob"
                    else {}
                },
            )
        if method == "createRecord":
            body = json.loads(request.content)
            assert body["rkey"] == release.rkey and body["repo"] == DID
            assert body["record"] == release.record()
            record.update(body["record"])
            if mode in ("lost", "conflict"):
                raise httpx.ReadTimeout("uncertain")
            return httpx.Response(200, json={"uri": release.uri, "cid": CID})
        assert method == "getRecord"
        assert request.url.params["rkey"] == release.rkey
        return httpx.Response(
            200,
            json={
                "uri": release.uri,
                "cid": CID,
                "value": record if mode != "conflict" else {},
            },
        )

    client = Client("https://pds.test")
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        monkeypatch.setattr(client.request, "_client", http)
        with pytest.raises(ValueError, match="changed"):
            publish_public_wav(client, release, data + b"!")
        assert not calls
        if mode.startswith("wrong"):
            with pytest.raises(ValueError):
                publish_public_wav(client, release, data)
            assert "createRecord" not in calls
            assert ("uploadBlob" in calls) == (mode == "wrong-blob")
        elif mode == "conflict":
            with pytest.raises(Unconfirmed):
                publish_public_wav(client, release, data)
        else:
            assert publish_public_wav(client, release, data) == CID
            assert calls == ["getSession", "uploadBlob", "createRecord", "getRecord"]


@pytest.mark.parametrize("status", ["pending", "rejected", "indexed", "stale"])
def test_projection(monkeypatch, status):
    uri = f"at://{DID}/fm.plyr.track/3n2zqt7q3v522"

    def get(url, params, timeout):
        assert params["uri"] == uri
        if url.endswith("awaitRecord"):
            assert params["cid"] == CID
            data = {
                "uri": uri,
                "cid": CID,
                "status": "indexed" if status == "stale" else status,
            }
        else:
            assert status in ("indexed", "stale")
            data = {
                "record": {"uri": uri, "cid": CID if status == "indexed" else "other"},
                "availability": {"status": "preparing"},
            }
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    if status == "stale":
        with pytest.raises(Unconfirmed):
            projection(uri, CID)
    else:
        result = projection(uri, CID)
        assert result["status"] == status
        assert result.get("playback") == ("preparing" if status == "indexed" else None)
