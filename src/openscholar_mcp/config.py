"""Configuration loaded from environment variables or .env file."""

from __future__ import annotations

import sys
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from openscholar_mcp import __version__


class Settings(BaseSettings):
    """Runtime settings for OpenScholar MCP."""

    model_config = SettingsConfigDict(
        env_prefix="OPENSCHOLAR_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    email: str | None = None
    openalex_api_key: str | None = None
    proxy: str | None = None
    cache_dir: Path = Path.home() / ".cache" / "openscholar-mcp"
    search_cache_ttl_seconds: int = 86400
    detail_cache_ttl_seconds: int = 604800
    journal_tags_path: Path | None = None
    ppt_master_dir: Path | None = None
    university: str | None = None
    department: str | None = None
    motto: str | None = None
    logo_path: Path | None = None
    primary_color: str = "#660874"
    presenter: str | None = None
    advisor: str | None = None
    contact: str | None = None
    request_timeout_seconds: float = 15.0

    @property
    def cache_db_path(self) -> Path:
        return self.cache_dir / "cache.db"

    def resolve_ppt_master_dir(self) -> Path | None:
        """Locate the hugohe3/ppt-master engine directory if installed."""
        candidates: list[Path] = []
        if self.ppt_master_dir is not None:
            candidates.append(self.ppt_master_dir)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "engines" / "ppt-master")
        if getattr(sys, "frozen", False):
            candidates.append(Path(sys.executable).resolve().parent / "engines" / "ppt-master")
        candidates.append(Path.cwd() / "engines" / "ppt-master")
        repo_root = Path(__file__).resolve().parents[2]
        candidates.append(repo_root / "engines" / "ppt-master")
        for candidate in candidates:
            script = candidate / "skills" / "ppt-master" / "scripts" / "svg_to_pptx.py"
            if script.is_file():
                return candidate
        return None

    @property
    def user_agent(self) -> str:
        base = f"OpenScholarMCP/{__version__}"
        if self.email:
            return f"{base} (https://github.com/openscholar-mcp/openscholar-mcp; mailto:{self.email})"
        return f"{base} (https://github.com/openscholar-mcp/openscholar-mcp)"


def get_settings() -> Settings:
    """Instantiate settings from the current environment."""
    return Settings()
