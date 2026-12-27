"""Base provider interface and publisher identifier mappings."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from openscholar_mcp.core.models import Paper, SearchFilter

PUBLISHER_METADATA: dict[str, dict[str, str]] = {
    "mdpi": {
        "crossref_prefix": "10.3390",
        "openalex_org_id": "P4310310987",
        "display_name": "MDPI",
    },
    "ieee": {
        "crossref_prefix": "10.1109",
        "openalex_org_id": "P4310319808",
        "display_name": "IEEE",
    },
    "elsevier": {
        "crossref_prefix": "10.1016",
        "openalex_org_id": "P4310320990",
        "display_name": "Elsevier",
    },
    "springer": {
        "crossref_prefix": "10.1007",
        "openalex_org_id": "P4310319965",
        "display_name": "Springer",
    },
    "nature": {
        "crossref_prefix": "10.1038",
        "openalex_org_id": "P4310319908",
        "display_name": "Springer Nature",
    },
    "wiley": {
        "crossref_prefix": "10.1002",
        "openalex_org_id": "P4310320595",
        "display_name": "Wiley",
    },
    "acm": {
        "crossref_prefix": "10.1145",
        "openalex_org_id": "P4310319798",
        "display_name": "ACM",
    },
    "acs": {
        "crossref_prefix": "10.1021",
        "openalex_org_id": "P4310320006",
        "display_name": "American Chemical Society",
    },
    "plos": {
        "crossref_prefix": "10.1371",
        "openalex_org_id": "P4310315706",
        "display_name": "PLOS",
    },
    "frontiers": {
        "crossref_prefix": "10.3389",
        "openalex_org_id": "P4310320527",
        "display_name": "Frontiers",
    },
    "taylor & francis": {
        "crossref_prefix": "10.1080",
        "openalex_org_id": "P4310320547",
        "display_name": "Taylor & Francis",
    },
}

_PUBLISHER_ALIASES: dict[str, str] = {
    "springer nature": "springer",
    "taylor and francis": "taylor & francis",
    "tandf": "taylor & francis",
    "t&f": "taylor & francis",
    "science direct": "elsevier",
    "sciencedirect": "elsevier",
    "american chemical society": "acs",
    "association for computing machinery": "acm",
    "institute of electrical and electronics engineers": "ieee",
}


def resolve_publisher(raw: str | None) -> dict[str, str] | None:
    """Resolve a publisher name/alias to its Crossref prefix and OpenAlex org ID."""
    if not raw:
        return None
    key = raw.strip().lower()
    if key in _PUBLISHER_ALIASES:
        key = _PUBLISHER_ALIASES[key]
    return PUBLISHER_METADATA.get(key)


class BaseProvider(ABC):
    """Abstract base class for upstream scholarly metadata providers."""

    name: str

    def __init__(self, **kwargs: Any) -> None:
        self._extra = kwargs

    @abstractmethod
    async def search(self, search_filter: SearchFilter) -> list[Paper]:
        """Search papers matching the given filter."""

    @abstractmethod
    async def get_paper(self, identifier: str) -> Paper | None:
        """Fetch detailed metadata for a single paper by identifier."""
