"""Auto-fetch university emblem / logo from official university websites."""

from __future__ import annotations

import io
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image

KNOWN_UNIVERSITY_URLS: dict[str, list[str]] = {
    "清华大学": ["https://vi.tsinghua.edu.cn/", "https://www.tsinghua.edu.cn/"],
    "北京大学": ["https://www.pku.edu.cn/"],
    "浙江大学": ["https://www.zju.edu.cn/"],
    "复旦大学": ["https://www.fudan.edu.cn/"],
    "上海交通大学": ["https://www.sjtu.edu.cn/"],
    "中国科学技术大学": ["https://www.ustc.edu.cn/"],
    "南京大学": ["https://www.nju.edu.cn/"],
    "武汉大学": ["https://www.whu.edu.cn/"],
    "华中科技大学": ["https://www.hust.edu.cn/"],
    "中山大学": ["https://www.sysu.edu.cn/"],
    "哈尔滨工业大学": ["https://www.hit.edu.cn/"],
    "西安交通大学": ["https://www.xjtu.edu.cn/"],
    "北京航空航天大学": ["https://www.buaa.edu.cn/"],
    "同济大学": ["https://www.tongji.edu.cn/"],
    "南开大学": ["https://www.nankai.edu.cn/"],
    "天津大学": ["https://www.tju.edu.cn/"],
    "厦门大学": ["https://www.xmu.edu.cn/"],
    "四川大学": ["https://www.scu.edu.cn/"],
    "东南大学": ["https://www.seu.edu.cn/"],
    "北京理工大学": ["https://www.bit.edu.cn/"],
}

_LOGO_KEYWORDS = ("logo", "xiaohui", "emblem", "badge", "brand", "vi", "校徽", "标志", "header")
_BAD_KEYWORDS = ("banner", "bg", "background", "swiper", "slide", "news", "photo", "qr", "wechat")


class _LogoHTMLParser(HTMLParser):
    """Collect candidate logo/icon URLs with heuristic priority scores."""

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.candidates: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag == "img":
            src = attr_map.get("src") or attr_map.get("data-src") or ""
            if not src or src.startswith("data:"):
                return
            full = urljoin(self.base_url, src)
            text_blob = f"{src} {attr_map.get('alt', '')} {attr_map.get('class', '')} {attr_map.get('id', '')}".lower()
            score = 10
            if any(k in text_blob for k in _LOGO_KEYWORDS):
                score += 50
            if any(k in text_blob for k in _BAD_KEYWORDS):
                score -= 35
            if full.lower().endswith(".png"):
                score += 20
            elif full.lower().endswith((".webp", ".jpg", ".jpeg")):
                score += 10
            elif full.lower().endswith(".svg"):
                score -= 20
            self.candidates.append((score, full))
        elif tag == "link":
            rel = attr_map.get("rel", "").lower()
            href = attr_map.get("href", "")
            if not href or href.startswith("data:"):
                return
            full = urljoin(self.base_url, href)
            if "apple-touch-icon" in rel:
                self.candidates.append((55, full))
            elif "icon" in rel:
                self.candidates.append((25, full))
        elif tag == "meta":
            prop = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "")
            if prop == "og:image" and content and not content.startswith("data:"):
                self.candidates.append((15, urljoin(self.base_url, content)))


def _resolve_target_urls(query_or_url: str) -> list[str]:
    q = query_or_url.strip()
    if not q:
        return []
    if q.startswith(("http://", "https://")):
        return [q]
    if re.match(r"^[a-zA-Z0-9.-]+\.(edu\.cn|edu|ac\.cn|org|com)(/.*)?$", q):
        return [f"https://{q}"]
    if q in KNOWN_UNIVERSITY_URLS:
        return KNOWN_UNIVERSITY_URLS[q]
    for name, urls in KNOWN_UNIVERSITY_URLS.items():
        if name in q or q in name:
            return urls
    return []


async def fetch_university_logo(
    university_or_url: str,
    dest_dir: Path,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fetch and validate an emblem/logo image from an official university website."""
    urls = _resolve_target_urls(university_or_url)
    if not urls:
        raise ValueError(
            f"未找到“{university_or_url}”的内置官网地址，请直接填入学校官网或校徽页面 URL（如 https://www.xxx.edu.cn）。"
        )

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(15.0, connect=8.0),
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OpenScholarStudio/0.1"},
    )
    try:
        all_candidates: list[tuple[int, str, str]] = []
        last_err: str | None = None

        for page_url in urls:
            try:
                resp = await client.get(page_url)
                resp.raise_for_status()
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
                continue

            ctype = (resp.headers.get("content-type") or "").lower()
            if ctype.startswith("image/"):
                all_candidates.append((100, str(resp.url), str(resp.url)))
                break

            parser = _LogoHTMLParser(str(resp.url))
            parser.feed(resp.text)
            for score, img_url in parser.candidates:
                all_candidates.append((score, img_url, str(resp.url)))

        if not all_candidates:
            raise RuntimeError(f"无法从官网解析校徽图片（{last_err or '未找到候选图片'}）。")

        # Deduplicate and sort descending by score
        seen: set[str] = set()
        ranked: list[tuple[int, str, str]] = []
        for score, img_url, page_url in sorted(all_candidates, key=lambda x: x[0], reverse=True):
            if img_url not in seen:
                seen.add(img_url)
                ranked.append((score, img_url, page_url))

        dest_dir.mkdir(parents=True, exist_ok=True)
        for _score, img_url, page_url in ranked[:12]:
            try:
                img_resp = await client.get(img_url)
                img_resp.raise_for_status()
                raw = img_resp.content
                if len(raw) < 64 or len(raw) > 5 * 1024 * 1024:
                    continue
                with Image.open(io.BytesIO(raw)) as im:
                    w, h = im.size
                    if w < 32 or h < 32:
                        continue
                    ext = (im.format or "PNG").lower()
                    if ext == "jpeg":
                        ext = "jpg"
                    elif ext not in ("png", "jpg", "webp"):
                        ext = "png"
                    host = urlparse(page_url).hostname or "school"
                    safe_host = re.sub(r"[^a-zA-Z0-9_-]+", "_", host)
                    dest = (dest_dir / f"{safe_host}_emblem.{ext}").resolve()
                    im.save(dest)
                    return {
                        "logo_path": str(dest),
                        "filename": dest.name,
                        "source_url": img_url,
                        "page_url": page_url,
                        "width": w,
                        "height": h,
                    }
            except Exception:  # noqa: BLE001
                continue

        raise RuntimeError("已访问官网但未能下载到有效的 PNG/JPG 校徽图片，请尝试直接填写校徽页面 URL 或手动上传。")
    finally:
        if owns_client:
            await client.aclose()
