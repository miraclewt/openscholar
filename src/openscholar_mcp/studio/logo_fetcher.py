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
    # 985 / C9 / 知名高校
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
    "山东大学": ["https://www.sdu.edu.cn/"],
    "吉林大学": ["https://www.jlu.edu.cn/"],
    "中南大学": ["https://www.csu.edu.cn/"],
    "湖南大学": ["https://www.hnu.edu.cn/"],
    "重庆大学": ["https://www.cqu.edu.cn/"],
    "电子科技大学": ["https://www.uestc.edu.cn/"],
    "大连理工大学": ["https://www.dlut.edu.cn/"],
    "西北工业大学": ["https://www.nwpu.edu.cn/"],
    "兰州大学": ["https://www.lzu.edu.cn/"],
    "中国海洋大学": ["https://www.ouc.edu.cn/"],
    "华南理工大学": ["https://www.scut.edu.cn/"],
    "北京师范大学": ["https://www.bnu.edu.cn/"],
    "华东师范大学": ["https://www.ecnu.edu.cn/"],
    "中国农业大学": ["https://www.cau.edu.cn/"],
    "中国人民大学": ["https://www.ruc.edu.cn/"],
    "东北大学": ["https://www.neu.edu.cn/"],
    "西北农林科技大学": ["https://www.nwafu.edu.cn/"],
    "中央民族大学": ["https://www.muc.edu.cn/"],
    "国防科技大学": ["https://www.nudt.edu.cn/"],
    # 211 / 双一流及中国科学院
    "中国科学院大学": ["https://www.ucas.ac.cn/"],
    "中国科学院": ["https://www.cas.cn/"],
    "北京科技大学": ["https://www.ustb.edu.cn/"],
    "北京交通大学": ["https://www.bjtu.edu.cn/"],
    "北京邮电大学": ["https://www.bupt.edu.cn/"],
    "北京化工大学": ["https://www.buct.edu.cn/"],
    "北京工业大学": ["https://www.bjut.edu.cn/"],
    "中国石油大学": ["https://www.cup.edu.cn/"],
    "中国地质大学": ["https://www.cug.edu.cn/"],
    "中国矿业大学": ["https://www.cumt.edu.cn/"],
    "华北电力大学": ["https://www.ncepu.edu.cn/"],
    "上海大学": ["https://www.shu.edu.cn/"],
    "华东理工大学": ["https://www.ecust.edu.cn/"],
    "东华大学": ["https://www.dhu.edu.cn/"],
    "南京航空航天大学": ["https://www.nuaa.edu.cn/"],
    "南京理工大学": ["https://www.njust.edu.cn/"],
    "河海大学": ["https://www.hhu.edu.cn/"],
    "苏州大学": ["https://www.suda.edu.cn/"],
    "江南大学": ["https://www.jiangnan.edu.cn/"],
    "合肥工业大学": ["https://www.hfut.edu.cn/"],
    "哈尔滨工程大学": ["https://www.hrbeu.edu.cn/"],
    "西安电子科技大学": ["https://www.xidian.edu.cn/"],
    "西北大学": ["https://www.nwu.edu.cn/"],
    "武汉理工大学": ["https://www.whut.edu.cn/"],
    "华中师范大学": ["https://www.ccnu.edu.cn/"],
    "华中农业大学": ["https://www.hzau.edu.cn/"],
    "西南交通大学": ["https://www.swjtu.edu.cn/"],
    "西南大学": ["https://www.swu.edu.cn/"],
    "暨南大学": ["https://www.jnu.edu.cn/"],
    "华南师范大学": ["https://www.scnu.edu.cn/"],
    "深圳大学": ["https://www.szu.edu.cn/"],
    "南方科技大学": ["https://www.sustech.edu.cn/"],
    "西湖大学": ["https://www.westlake.edu.cn/"],
    "香港大学": ["https://www.hku.hk/"],
    "香港中文大学": ["https://www.cuhk.edu.hk/"],
    "香港科技大学": ["https://www.ust.hk/"],
    "香港理工大学": ["https://www.polyu.edu.hk/"],
    "香港城市大学": ["https://www.cityu.edu.hk/"],
    "澳门大学": ["https://www.um.edu.mo/"],
    "MIT": ["https://www.mit.edu/"],
    "Stanford University": ["https://www.stanford.edu/"],
    "Harvard University": ["https://www.harvard.edu/"],
    "University of Oxford": ["https://www.ox.ac.uk/"],
    "University of Cambridge": ["https://www.cam.ac.uk/"],
    "National University of Singapore": ["https://www.nus.edu.sg/"],
    "Nanyang Technological University": ["https://www.ntu.edu.sg/"],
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


async def _lookup_university_homepage_online(
    query: str,
    client: httpx.AsyncClient,
) -> list[str]:
    """Best-effort lookup of university homepage URL via OpenAlex Institutions API."""
    try:
        resp = await client.get(
            "https://api.openalex.org/institutions",
            params={"search": query, "per-page": 3},
            timeout=8.0,
        )
        if resp.status_code != 200:
            return []
        results = resp.json().get("results") or []
        urls: list[str] = []
        for item in results:
            hp = (item.get("homepage_url") or "").strip()
            if hp.startswith(("http://", "https://")) and hp not in urls:
                urls.append(hp)
        return urls
    except Exception:  # noqa: BLE001
        return []


async def fetch_university_logo(
    university_or_url: str,
    dest_dir: Path,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fetch and validate an emblem/logo image from an official university website."""
    urls = _resolve_target_urls(university_or_url)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(15.0, connect=8.0),
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OpenScholarStudio/0.1"},
    )
    try:
        if not urls and university_or_url.strip():
            urls = await _lookup_university_homepage_online(university_or_url.strip(), client)
        if not urls:
            raise ValueError(
                f"未找到“{university_or_url}”的内置官网地址，请直接填入学校官网或校徽页面 URL（如 https://www.xxx.edu.cn）。"
            )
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
