"""Async SQLite TTL cache to protect upstream academic APIs from repeated calls."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import aiosqlite


class SQLiteCache:
    """Simple key-value JSON cache backed by aiosqlite with per-entry TTL."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._initialized = False

    @staticmethod
    def make_key(namespace: str, payload: dict[str, Any]) -> str:
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        digest = hashlib.sha256(f"{namespace}:{canonical}".encode()).hexdigest()
        return f"{namespace}:{digest}"

    async def _ensure_schema(self) -> None:
        if self._initialized:
            return
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS kv_cache (
                    cache_key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            await db.commit()
        self._initialized = True

    async def get(self, key: str) -> Any | None:
        await self._ensure_schema()
        now = time.time()
        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(
                "SELECT value, expires_at FROM kv_cache WHERE cache_key = ?",
                (key,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return None
            value, expires_at = row
            if expires_at <= now:
                await db.execute("DELETE FROM kv_cache WHERE cache_key = ?", (key,))
                await db.commit()
                return None
            return json.loads(value)

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        await self._ensure_schema()
        expires_at = time.time() + ttl_seconds
        serialized = json.dumps(value, ensure_ascii=False, default=str)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO kv_cache (cache_key, value, expires_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    value = excluded.value,
                    expires_at = excluded.expires_at
                """,
                (key, serialized, expires_at),
            )
            await db.commit()
