"""Track references resolve to integer IDs in both clients."""

import pytest
from plyrfm import AsyncPlyrClient, PlyrClient


@pytest.mark.parametrize("ref", [42, "42"])
async def test_track_ids_resolve_to_integers(ref: int | str) -> None:
    with PlyrClient() as sync:
        resolved = sync.tracks._resolve_id(ref)
    assert resolved == 42 and isinstance(resolved, int)
    async with AsyncPlyrClient() as client:
        resolved = await client.tracks._resolve_id(ref)
    assert resolved == 42 and isinstance(resolved, int)
