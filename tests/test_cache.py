"""Unit tests for SQLite TTL cache and local journal tag matcher."""

import asyncio
import json
from pathlib import Path

from openscholar_mcp.core.cache import SQLiteCache
from openscholar_mcp.core.journal_tags import JournalTagMatcher


async def test_sqlite_cache_hit_miss_and_ttl(tmp_path: Path) -> None:
    cache = SQLiteCache(tmp_path / "nested" / "cache.db")
    key = SQLiteCache.make_key("search", {"q": "battery", "limit": 5})
    assert await cache.get(key) is None

    await cache.set(key, {"items": [1, 2, 3]}, ttl_seconds=60)
    assert await cache.get(key) == {"items": [1, 2, 3]}

    short_key = SQLiteCache.make_key("search", {"q": "expire"})
    await cache.set(short_key, {"ok": True}, ttl_seconds=1)
    await asyncio.sleep(1.1)
    assert await cache.get(short_key) is None


def test_journal_tag_matcher_csv_and_json(tmp_path: Path) -> None:
    csv_path = tmp_path / "journals.csv"
    csv_path.write_text(
        "issn,journal,tags\n1996-1073,Energies,JCR Q3;MDPI\n0028-0836,Nature,Top;JCR Q1\n",
        encoding="utf-8",
    )
    matcher = JournalTagMatcher(csv_path)
    assert matcher.match(["19961073"], None) == ["JCR Q3", "MDPI"]
    assert matcher.match(None, "nature") == ["Top", "JCR Q1"]
    assert matcher.match(["0000-0000"], "Unknown") == []

    json_path = tmp_path / "journals.json"
    json_path.write_text(
        json.dumps({"1996-1073": ["OA", "Energy"], "IEEE Access": ["OA", "IEEE"]}),
        encoding="utf-8",
    )
    jmatcher = JournalTagMatcher(json_path)
    assert jmatcher.match(["1996-1073"], None) == ["OA", "Energy"]
    assert jmatcher.match([], "ieee access") == ["OA", "IEEE"]

    missing_matcher = JournalTagMatcher(tmp_path / "missing.csv")
    assert missing_matcher.match(["1996-1073"], "Energies") == []
