"""Optional local journal tag matcher (CSV or JSON) for custom quartiles/CCF/alerts."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from openscholar_mcp.core.models import normalize_issn

_SPLIT_TAGS_RE = re.compile(r"[;|,]+")
DEFAULT_CAS_STARTER_PATH = (
    Path(__file__).resolve().parents[1] / "assets" / "cas_partitions_starter.json"
)


def _split_tags(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    else:
        items = [part.strip() for part in _SPLIT_TAGS_RE.split(raw)]
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def parse_cas_tier(tags: list[str]) -> tuple[int, str | None]:
    """Parse CAS partition (中科院分区) score (0-100) and normalized display label."""
    if not tags:
        return 0, None
    joined = " ".join(tags).lower()
    is_top = "top" in joined or "顶刊" in joined

    if "中科院1区" in joined or "1区" in joined or re.search(r"\bq1\b", joined):
        if is_top:
            return 100, "中科院1区 Top"
        return 92, "中科院1区"
    if "中科院2区" in joined or "2区" in joined or re.search(r"\bq2\b", joined):
        if is_top:
            return 82, "中科院2区 Top"
        return 76, "中科院2区"
    if "中科院3区" in joined or "3区" in joined or re.search(r"\bq3\b", joined):
        return 56, "中科院3区"
    if "中科院4区" in joined or "4区" in joined or re.search(r"\bq4\b", joined):
        return 36, "中科院4区"
    return 0, None


def _normalize_cas_csv_partition(raw_part: str, raw_top: str = "") -> list[str]:
    """Normalize a CAS partition CSV cell (e.g. '1', '1区', '2区', 'Q1') into standard tag(s)."""
    part = raw_part.strip()
    if not part:
        return []
    top_flag = raw_top.strip().lower() in ("是", "yes", "true", "1", "top")
    m = re.search(r"([1-4])\s*区?", part)
    if ("中科院" in part or "区" in part or re.fullmatch(r"[1-4]", part)) and m:
        tier = m.group(1)
        is_top = top_flag or "top" in part.lower()
        tag = f"中科院{tier}区 Top" if is_top else f"中科院{tier}区"
        return [tag]
    return _split_tags(part)


class JournalTagMatcher:
    """Loads built-in CAS starter partitions plus optional user-supplied CSV/JSON tags."""

    def __init__(self, path: Path | None = None, load_default_cas: bool | None = None) -> None:
        self._by_issn: dict[str, list[str]] = {}
        self._by_name: dict[str, list[str]] = {}
        use_default = (path is None) if load_default_cas is None else load_default_cas
        if use_default and DEFAULT_CAS_STARTER_PATH.is_file():
            self._load(DEFAULT_CAS_STARTER_PATH)
        if path is not None:
            self._load(path)

    def count(self) -> int:
        """Return total number of indexed journal/ISSN keys."""
        return len(self._by_issn) + len(self._by_name)

    def _add(self, key_map: dict[str, list[str]], key: str, tags: list[str]) -> None:
        existing = key_map.setdefault(key, [])
        for tag in tags:
            if tag not in existing:
                existing.append(tag)

    def _load(self, path: Path) -> None:
        if not path.is_file():
            return
        suffix = path.suffix.lower()
        if suffix == ".json":
            self._load_json(path)
        elif suffix == ".csv":
            self._load_csv(path)

    def _load_json(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        for raw_key, raw_tags in data.items():
            tags = _split_tags(raw_tags) if isinstance(raw_tags, (list, str)) else []
            if not tags:
                continue
            norm_issn = normalize_issn(str(raw_key))
            if norm_issn:
                self._add(self._by_issn, norm_issn, tags)
            else:
                self._add(self._by_name, str(raw_key).strip().lower(), tags)

    def _load_csv(self, path: Path) -> None:
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    lowered = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
                    raw_tags = (
                        lowered.get("tags")
                        or lowered.get("大类分区")
                        or lowered.get("中科院分区")
                        or lowered.get("partition")
                        or ""
                    )
                    raw_top = (
                        lowered.get("top")
                        or lowered.get("是否top")
                        or lowered.get("top期刊")
                        or ""
                    )
                    if not raw_tags:
                        continue
                    is_cas_col = any(
                        lowered.get(col) for col in ("大类分区", "中科院分区", "partition")
                    ) and not lowered.get("tags")
                    tags = (
                        _normalize_cas_csv_partition(raw_tags, raw_top)
                        if is_cas_col
                        else _split_tags(raw_tags)
                    )
                    if not tags:
                        continue
                    issn_raw = lowered.get("issn") or lowered.get("eissn") or ""
                    issn_val = normalize_issn(issn_raw)
                    if issn_val:
                        self._add(self._by_issn, issn_val, tags)
                    journal_val = (
                        lowered.get("journal")
                        or lowered.get("期刊名称")
                        or lowered.get("期刊")
                        or lowered.get("title")
                        or ""
                    ).lower()
                    if journal_val:
                        self._add(self._by_name, journal_val, tags)
        except OSError:
            return

    def match(self, issns: list[str] | None = None, journal_name: str | None = None) -> list[str]:
        """Return deduplicated custom tags matching any provided ISSN or journal name."""
        matched: list[str] = []
        seen: set[str] = set()

        def append_all(tags: list[str]) -> None:
            for tag in tags:
                if tag not in seen:
                    seen.add(tag)
                    matched.append(tag)

        for issn in issns or []:
            norm = normalize_issn(issn)
            if norm and norm in self._by_issn:
                append_all(self._by_issn[norm])

        if journal_name:
            name_key = journal_name.strip().lower()
            if name_key in self._by_name:
                append_all(self._by_name[name_key])

        return matched
