"""Bridge between OpenScholar MCP and hugohe3/ppt-master using restrained academic templates."""

from __future__ import annotations

import contextlib
import html
import io
import json
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from openscholar_mcp.config import Settings
from openscholar_mcp.core.models import Paper
from openscholar_mcp.formatters.citations import format_bibtex, format_gbt7714

SlideLayout = Literal[
    "cover",
    "toc",
    "section",
    "bullets",
    "pillars",
    "two_column",
    "comparison_table",
    "roadmap",
    "references",
    "closing",
]

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+")
_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

FONT_SANS = "Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif"
FONT_CALLIGRAPHY = "STXingkai, 华文行楷, Kaiti SC, STKaiti, Microsoft YaHei, serif"
FONT_SERIF_EN = "Georgia, Times New Roman, serif"
_DEFAULT_EMBLEM_PATH = Path(__file__).resolve().parents[1] / "assets" / "tsinghua_emblem.png"


class InstitutionProfile(BaseModel):
    """Universal university/lab branding applied across cover, content, and closing slides."""

    university: str = "清华大学"
    university_en: str | None = "Tsinghua University"
    department: str | None = None
    motto: str | None = "自强不息 · 厚德载物"
    logo_path: str | None = None
    show_logo_placeholder: bool = False
    primary_color: str = "#660874"
    presenter: str | None = None
    advisor: str | None = None
    contact: str | None = None


class _LogoAsset(BaseModel):
    rel_href: str
    width_px: int
    height_px: int


class SlideSpec(BaseModel):
    """Structured slide specification rendered onto a restrained academic Deck template."""

    layout: SlideLayout = "bullets"
    title: str
    subtitle: str | None = None
    chapter_num: str | None = None
    section_label: str | None = None
    key_message: str | None = None
    closing_message: str | None = None
    organization: str | None = None
    author: str | None = None
    date: str | None = None
    contact_info: str | None = None
    toc_items: list[dict[str, str]] = Field(default_factory=list)
    cards: list[dict[str, str]] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    left_title: str | None = None
    left_bullets: list[str] = Field(default_factory=list)
    left_emphasis: bool = False
    right_title: str | None = None
    right_bullets: list[str] = Field(default_factory=list)
    right_emphasis: bool = False
    table_headers: list[str] = Field(default_factory=list)
    table_rows: list[list[str]] = Field(default_factory=list)
    column_widths: list[float] | None = None
    footer: str | None = None
    notes: str | None = None


def _mix_with_white(hex_color: str, strength: float) -> str:
    """Blend hex_color toward white (strength=1.0 -> solid, 0.0 -> white)."""
    r = int(hex_color[1:3], 16)
    g = int(hex_color[3:5], 16)
    b = int(hex_color[5:7], 16)
    nr = round(255 + (r - 255) * strength)
    ng = round(255 + (g - 255) * strength)
    nb = round(255 + (b - 255) * strength)
    return f"#{nr:02X}{ng:02X}{nb:02X}"


def build_academic_palette(primary_hex: str | None) -> dict[str, str]:
    """Build a restrained 1-primary + neutral white/gray + rare crimson emphasis palette."""
    candidate = (primary_hex or "").strip()
    primary = candidate.upper() if _HEX_COLOR_RE.match(candidate) else "#00578D"
    return {
        "primary": primary,
        "primary_mid": _mix_with_white(primary, 0.42),
        "primary_tint": _mix_with_white(primary, 0.11),
        "primary_soft": _mix_with_white(primary, 0.045),
        "paper": "#FFFFFF",
        "surface": "#F8FAFC",
        "text": "#1E293B",
        "muted": "#475569",
        "subtle": "#64748B",
        "rule": "#CBD5E1",
        "rule_light": "#E2E8F0",
        "emphasis": "#B5121B",
        "emphasis_soft": "#FEF2F2",
    }


def _recolor_template_svg(svg: str, palette: dict[str, str]) -> str:
    """Re-skin grant_defense base template chrome to the school's single primary color."""
    replacements = {
        "#00578D": palette["primary"],
        "#00578d": palette["primary"],
        "#88B6CF": palette["primary_mid"],
        "#88b6cf": palette["primary_mid"],
        "#F7FBFF": palette["primary_soft"],
        "#f7fbff": palette["primary_soft"],
        "#A6BDCD": palette["rule"],
        "#a6bdcd": palette["rule"],
        "#152536": palette["text"],
        "#405F76": palette["muted"],
        "#405f76": palette["muted"],
        # Remove loud red underline on the cover so chrome stays strictly monochromatic
        "#B5121B": palette["primary"],
        "#b5121b": palette["primary"],
    }
    for old, new in replacements.items():
        svg = svg.replace(old, new)
    return svg


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def _char_width_units(ch: str) -> float:
    code = ord(ch)
    if (
        0x2E80 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0xFF00 <= code <= 0xFF60
        or 0x3000 <= code <= 0x303F
    ):
        return 1.0
    if ch.isupper():
        return 0.62
    if ch.isspace():
        return 0.30
    return 0.54


def _text_width_px(text: str, font_size: float) -> float:
    return sum(_char_width_units(ch) for ch in text) * font_size


def _fit_single_line_font(text: str, max_width_px: float, max_size: float, min_size: float) -> float:
    if not text:
        return max_size
    est = _text_width_px(text, max_size)
    if est <= max_width_px:
        return max_size
    scaled = max_size * (max_width_px / est) * 0.96
    return max(min_size, round(scaled, 1))


def wrap_text(text: str, max_width_px: float, font_size: float) -> list[str]:
    """Wrap mixed CJK and Latin text conservatively to fit within max_width_px."""
    max_units = max(4.0, (max_width_px * 0.94) / font_size)
    paragraphs = text.replace("\r\n", "\n").split("\n")
    wrapped_lines: list[str] = []

    for para in paragraphs:
        stripped = para.strip()
        if not stripped:
            continue
        current = ""
        current_units = 0.0
        idx = 0
        length = len(stripped)
        while idx < length:
            ch = stripped[idx]
            if ch.isascii() and ch.isalnum():
                end = idx
                while end < length and stripped[end].isascii() and (
                    stripped[end].isalnum() or stripped[end] in "-_./:+"
                ):
                    end += 1
                token = stripped[idx:end]
                token_units = sum(_char_width_units(c) for c in token)
                if current and current_units + token_units > max_units:
                    wrapped_lines.append(current.rstrip())
                    current = ""
                    current_units = 0.0
                if token_units > max_units:
                    for tc in token:
                        tu = _char_width_units(tc)
                        if current and current_units + tu > max_units:
                            wrapped_lines.append(current.rstrip())
                            current = tc
                            current_units = tu
                        else:
                            current += tc
                            current_units += tu
                else:
                    current += token
                    current_units += token_units
                idx = end
                continue

            ch_units = _char_width_units(ch)
            if current and current_units + ch_units > max_units:
                wrapped_lines.append(current.rstrip())
                if ch.isspace():
                    current = ""
                    current_units = 0.0
                else:
                    current = ch
                    current_units = ch_units
            else:
                if not (ch.isspace() and not current):
                    current += ch
                    current_units += ch_units
            idx += 1

        if current.strip():
            wrapped_lines.append(current.rstrip())

    return wrapped_lines or [""]


def _render_text_lines(
    lines: list[str],
    x: float,
    y: float,
    font_size: float,
    line_height: float,
    fill: str,
    font_weight: str = "normal",
    text_anchor: str = "start",
    font_family: str = FONT_SANS,
    letter_spacing: float | None = None,
) -> str:
    tspans = []
    for i, line in enumerate(lines):
        dy = "0" if i == 0 else f"{line_height:.1f}"
        tspans.append(f'<tspan x="{x:.1f}" dy="{dy}">{_esc(line)}</tspan>')
    anchor_attr = "" if text_anchor == "start" else f' text-anchor="{text_anchor}"'
    weight_attr = "" if font_weight == "normal" else f' font-weight="{font_weight}"'
    ls_attr = "" if letter_spacing is None else f' letter-spacing="{letter_spacing:.1f}"'
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{font_size:.1f}"'
        f'{weight_attr}{ls_attr} fill="{fill}"{anchor_attr} font-family="{_esc(font_family)}">{"".join(tspans)}</text>'
    )


def _render_emblem_in_bar(
    cx: float,
    cy: float,
    size: float,
    logo_asset: _LogoAsset | None,
    show_placeholder: bool,
) -> str:
    """Render university emblem in a crisp white circular badge inside the top bar."""
    r = size / 2
    if logo_asset is not None:
        img_box = size * 0.88
        nat_w = max(1, logo_asset.width_px)
        nat_h = max(1, logo_asset.height_px)
        scale = min(img_box / nat_w, img_box / nat_h)
        draw_w = nat_w * scale
        draw_h = nat_h * scale
        return "\n".join(
            [
                f'<g id="top-bar-emblem" data-pptx-bounds="{int(cx - r)} {int(cy - r)} {int(size)} {int(size)}">',
                f'  <circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="#FFFFFF"/>',
                f'  <image href="{_esc(logo_asset.rel_href)}" x="{cx - draw_w / 2:.1f}" y="{cy - draw_h / 2:.1f}" width="{draw_w:.1f}" height="{draw_h:.1f}"/>',
                "</g>",
            ]
        )
    if not show_placeholder:
        return ""
    return "\n".join(
        [
            f'<g id="top-bar-emblem" data-pptx-bounds="{int(cx - r)} {int(cy - r)} {int(size)} {int(size)}">',
            f'  <circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="#FFFFFF" fill-opacity="0.14" stroke="#FFFFFF" stroke-opacity="0.65" stroke-width="1.2" stroke-dasharray="3 2"/>',
            f'  <text x="{cx:.1f}" y="{cy + 4:.1f}" font-size="10.5" fill="#FFFFFF" text-anchor="middle" font-family="{_esc(FONT_SANS)}">校徽</text>',
            "</g>",
        ]
    )


def _render_brand_top_bar(
    inst: InstitutionProfile,
    palette: dict[str, str],
    logo_asset: _LogoAsset | None,
) -> str:
    """Top 60px brand bar for Cover and Closing slides: school name left + emblem right."""
    univ = inst.university or "清华大学"
    univ_en = (
        inst.university_en
        if inst.university_en is not None
        else ("Tsinghua University" if univ == "清华大学" else "")
    )
    en_x = 36 + _text_width_px(univ, 27) + 20
    parts = [
        '<g id="brand-top-bar" data-pptx-bounds="0 0 1280 62">',
        f'  <rect x="0" y="0" width="1280" height="60" fill="{palette["primary"]}"/>',
        f'  <rect x="0" y="60" width="1280" height="2" fill="{palette["primary_mid"]}"/>',
        f'  <text x="36" y="39" font-size="27" letter-spacing="2" fill="#FFFFFF" font-family="{_esc(FONT_CALLIGRAPHY)}">{_esc(univ)}</text>',
    ]
    if univ_en:
        parts.append(
            f'  <text x="{en_x:.1f}" y="38" font-size="14" letter-spacing="0.8" fill="#FFFFFF" fill-opacity="0.88" font-family="{_esc(FONT_SERIF_EN)}">{_esc(univ_en)}</text>'
        )
    emblem = _render_emblem_in_bar(1222, 30, 44, logo_asset, inst.show_logo_placeholder)
    if emblem:
        parts.append(emblem)
    parts.append("</g>")
    return "\n".join(parts)


def _build_progress_steps(slides: list[SlideSpec]) -> list[tuple[int, str]]:
    """Build concise progress-bar steps mapped to content slide indices (1-based)."""
    steps: list[tuple[int, str]] = []
    sec_counter = 1
    for idx, sl in enumerate(slides, start=1):
        if sl.layout in ("cover", "closing"):
            continue
        if sl.layout == "toc":
            steps.append((idx, "目录"))
        elif sl.layout == "references":
            steps.append((idx, f"{sec_counter:02d} 参考文献"))
            sec_counter += 1
        elif sl.layout == "comparison_table":
            steps.append((idx, f"{sec_counter:02d} 横向对比"))
            sec_counter += 1
        elif sl.layout == "two_column":
            steps.append((idx, f"{sec_counter:02d} 研究空白"))
            sec_counter += 1
        elif sl.layout == "roadmap":
            steps.append((idx, f"{sec_counter:02d} 推进计划"))
            sec_counter += 1
        else:
            short = sl.section_label or (
                sl.title[:4] if len(sl.title) <= 4 else sl.title[:4]
            )
            if not re.match(r"^\d{2}\s", short):
                short = f"{sec_counter:02d} {short}"
            steps.append((idx, short))
            sec_counter += 1
    return steps[:6]


def _render_content_top_bar(
    slide_index: int,
    progress_steps: list[tuple[int, str]],
    title: str,
    inst: InstitutionProfile,
    palette: dict[str, str],
    logo_asset: _LogoAsset | None,
) -> str:
    """Top 60px Beamer-style progress bar + right emblem; slide title in body at y=114."""
    steps = progress_steps or [
        (2, "目录"),
        (3, "01 研究背景"),
        (4, "02 研究空白"),
        (5, "03 横向对比"),
        (6, "04 参考文献"),
    ]
    n = len(steps)
    step_w = min(160.0, 1120.0 / max(1, n))
    start_x = 36.0

    # Determine active step: exact match or nearest preceding step
    active_pos = 0
    for pos, (s_idx, _) in enumerate(steps):
        if slide_index >= s_idx:
            active_pos = pos

    parts = [
        '<g id="content-top-bar" data-pptx-bounds="0 0 1280 62">',
        f'  <rect x="0" y="0" width="1280" height="60" fill="{palette["primary"]}"/>',
        f'  <rect x="0" y="60" width="1280" height="2" fill="{palette["primary_mid"]}"/>',
    ]
    for pos, (_, label) in enumerate(steps):
        sx = start_x + pos * step_w
        is_active = pos == active_pos
        if is_active:
            parts.append(
                f'  <rect x="{sx:.1f}" y="0" width="{step_w:.1f}" height="60" fill="#FFFFFF" fill-opacity="0.16"/>'
            )
            parts.append(
                f'  <rect x="{sx:.1f}" y="55" width="{step_w:.1f}" height="5" fill="#FFFFFF"/>'
            )
        f_sz = 17.5 if is_active else 16.0
        f_wt = "700" if is_active else "400"
        f_op = "1" if is_active else "0.5"
        parts.append(
            f'  <text x="{sx + step_w / 2:.1f}" y="37" font-size="{f_sz:.1f}" font-weight="{f_wt}" '
            f'fill="#FFFFFF" fill-opacity="{f_op}" text-anchor="middle" font-family="{_esc(FONT_SANS)}">{_esc(label)}</text>'
        )
        if pos < n - 1:
            parts.append(
                f'  <line x1="{sx + step_w:.1f}" y1="18" x2="{sx + step_w:.1f}" y2="42" '
                'stroke="#FFFFFF" stroke-opacity="0.18" stroke-width="1"/>'
            )
    emblem = _render_emblem_in_bar(1222, 30, 44, logo_asset, inst.show_logo_placeholder)
    if emblem:
        parts.append(emblem)
    parts.append("</g>")

    title_sz = _fit_single_line_font(title, 1200, 28, 22)
    parts.extend(
        [
            '<g id="content-title-bar" data-pptx-bounds="36 82 1208 52">',
            f'  {_render_text_lines([title], 36, 114, title_sz, 34, palette["text"], "bold")}',
            f'  <line x1="36" y1="132" x2="1244" y2="132" stroke="{palette["rule_light"]}" stroke-width="1.2"/>',
            "</g>",
        ]
    )
    return "\n".join(parts)


def _render_bottom_bar(
    page_num: int,
    total_slides: int,
    inst: InstitutionProfile,
    palette: dict[str, str],
) -> str:
    """Bottom 36px brand bar: calligraphy motto left + Microsoft YaHei page number right."""
    motto = inst.motto or ""
    parts = [
        '<g id="brand-bottom-bar" data-pptx-bounds="0 682 1280 38">',
        f'  <rect x="0" y="682" width="1280" height="2" fill="{palette["primary_mid"]}"/>',
        f'  <rect x="0" y="684" width="1280" height="36" fill="{palette["primary"]}"/>',
    ]
    if motto:
        parts.append(
            f'  <text x="36" y="709" font-size="20" letter-spacing="2.5" fill="#FFFFFF" fill-opacity="0.96" font-family="{_esc(FONT_CALLIGRAPHY)}">{_esc(motto)}</text>'
        )
    parts.append(
        f'  <text x="1244" y="708" font-size="14.5" font-weight="700" fill="#FFFFFF" text-anchor="end" font-family="{_esc(FONT_SANS)}">{page_num:02d} / {total_slides:02d}</text>'
    )
    parts.append("</g>")
    return "\n".join(parts)


def _split_heading_body(text: str) -> tuple[str, str]:
    for sep in ("：", ":", " — ", " - "):
        if sep in text:
            head, tail = text.split(sep, 1)
            head = head.strip()
            tail = tail.strip()
            if 1 <= len(head) <= 22 and tail:
                return head, tail
    return "", text.strip()


def _render_logo_element(
    group_id: str,
    box_x: float,
    box_y: float,
    box_w: float,
    box_h: float,
    logo_asset: _LogoAsset | None,
    show_placeholder: bool,
    on_dark: bool = False,
    palette: dict[str, str] | None = None,
) -> str:
    """Render aspect-preserving university emblem or a subtle dashed placeholder slot."""
    pal = palette or build_academic_palette(None)
    if logo_asset is not None:
        nat_w = max(1, logo_asset.width_px)
        nat_h = max(1, logo_asset.height_px)
        pad = 6.0 if on_dark else 2.0
        avail_w = max(10.0, box_w - pad * 2)
        avail_h = max(10.0, box_h - pad * 2)
        scale = min(avail_w / nat_w, avail_h / nat_h)
        draw_w = nat_w * scale
        draw_h = nat_h * scale
        draw_x = box_x + (box_w - draw_w) / 2
        draw_y = box_y + (box_h - draw_h) / 2
        parts = [
            f'<g id="{group_id}" data-pptx-bounds="{int(box_x)} {int(box_y)} {int(box_w)} {int(box_h)}">',
        ]
        if on_dark:
            parts.append(
                f'  <rect x="{box_x:.1f}" y="{box_y:.1f}" width="{box_w:.1f}" height="{box_h:.1f}" '
                'rx="6" fill="#FFFFFF" opacity="0.96"/>'
            )
        parts.append(
            f'  <image href="{_esc(logo_asset.rel_href)}" x="{draw_x:.1f}" y="{draw_y:.1f}" '
            f'width="{draw_w:.1f}" height="{draw_h:.1f}"/>'
        )
        parts.append("</g>")
        return "\n".join(parts)

    if not show_placeholder:
        return ""

    border_color = "#FFFFFF" if on_dark else pal["rule"]
    text_color = "#FFFFFF" if on_dark else pal["subtle"]
    bg_attr = 'fill="#FFFFFF" fill-opacity="0.10"' if on_dark else f'fill="{pal["surface"]}"'
    font_sz = 14.0 if box_h <= 56 else 16.0
    label = "校徽预留位"
    return "\n".join(
        [
            f'<g id="{group_id}" data-pptx-bounds="{int(box_x)} {int(box_y)} {int(box_w)} {int(box_h)}">',
            f'  <rect x="{box_x:.1f}" y="{box_y:.1f}" width="{box_w:.1f}" height="{box_h:.1f}" '
            f'rx="6" {bg_attr} stroke="{border_color}" stroke-width="1.2" stroke-dasharray="5 4"/>',
            f'  {_render_text_lines([label], box_x + box_w / 2, box_y + box_h / 2 + font_sz * 0.36, font_sz, font_sz + 4, text_color, "normal", "middle")}',
            "</g>",
        ]
    )


def _infer_cover_cards(slide: SlideSpec) -> list[dict[str, str]]:
    if slide.cards:
        return slide.cards[:3]
    inferred: list[dict[str, str]] = []
    for idx, b in enumerate(slide.bullets[:3], start=1):
        head, body = _split_heading_body(b)
        inferred.append(
            {
                "badge": f"0{idx}",
                "heading": head or f"核心维度 {idx}",
                "body": body,
                "highlight": "",
            }
        )
    return inferred


def _render_cover_cards(
    cards: list[dict[str, str]],
    palette: dict[str, str],
    y0: float = 282.0,
    total_h: float = 248.0,
) -> str:
    if not cards:
        return ""
    n = max(1, min(len(cards), 3))
    x0, total_w = 48.0, 1184.0
    gap = 24.0
    card_w = (total_w - gap * (n - 1)) / n

    parts = [
        f'<g id="cover-overview-plate" data-pptx-bounds="{int(x0)} {int(y0)} {int(total_w)} {int(total_h)}">'
    ]
    for i, card in enumerate(cards[:n]):
        cx = x0 + i * (card_w + gap)
        badge = card.get("badge") or f"0{i + 1}"
        heading = card.get("heading") or f"维度 {i + 1}"
        body = card.get("body") or ""
        highlight = card.get("highlight") or ""

        parts.append(
            f'  <rect x="{cx:.1f}" y="{y0:.1f}" width="{card_w:.1f}" height="{total_h:.1f}" '
            f'fill="{palette["surface"]}" stroke="{palette["rule"]}" stroke-width="1"/>'
        )
        parts.append(
            f'  <rect x="{cx:.1f}" y="{y0:.1f}" width="{card_w:.1f}" height="3" fill="{palette["primary"]}"/>'
        )
        parts.append(
            f'  {_render_text_lines([badge], cx + 24, y0 + 44, 22, 26, palette["primary"], "bold")}'
        )
        h_size = _fit_single_line_font(heading, card_w - 48, 22, 18)
        parts.append(
            f'  {_render_text_lines([heading], cx + 24, y0 + 84, h_size, 28, palette["text"], "bold")}'
        )
        parts.append(
            f'  <line x1="{cx + 24:.1f}" y1="{y0 + 100:.1f}" x2="{cx + card_w - 24:.1f}" y2="{y0 + 100:.1f}" '
            f'stroke="{palette["rule"]}" stroke-width="0.9"/>'
        )
        body_lines = wrap_text(body, card_w - 48, 17.5)[:3]
        parts.append(
            f'  {_render_text_lines(body_lines, cx + 24, y0 + 132, 17.5, 27, palette["muted"])}'
        )
        if highlight:
            parts.append(
                f'  <rect x="{cx + 24:.1f}" y="{y0 + total_h - 46:.1f}" width="{card_w - 48:.1f}" height="30" fill="{palette["primary_tint"]}"/>'
            )
            hl_size = _fit_single_line_font(highlight, card_w - 64, 15.5, 14)
            parts.append(
                f'  {_render_text_lines([highlight], cx + card_w / 2, y0 + total_h - 25, hl_size, 18, palette["primary"], "bold", "middle")}'
            )
    parts.append("</g>")
    return "\n".join(parts)


def _render_minimal_card(
    group_id: str,
    x: float,
    y: float,
    w: float,
    h: float,
    num: str,
    title: str,
    accent: str,
    soft_bg: str,
    palette: dict[str, str],
    body_text: str | None = None,
    bullets: list[str] | None = None,
    highlight: str | None = None,
) -> str:
    """Swiss-minimal scientific card: pure white body, hairline border, sharp corners."""
    parts = [
        f'<g id="{group_id}" data-pptx-bounds="{int(x)} {int(y)} {int(w)} {int(h)}">',
        f'  <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" '
        f'fill="{palette["paper"]}" stroke="{palette["rule_light"]}" stroke-width="1.2"/>',
        f'  <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="3.5" fill="{accent}"/>',
        f'  <rect x="{x + 24:.1f}" y="{y + 24:.1f}" width="38" height="30" fill="{soft_bg}"/>',
        f'  {_render_text_lines([num], x + 43, y + 45, 16, 20, accent, "bold", "middle")}',
    ]
    t_size = _fit_single_line_font(title, w - 96, 21.5, 17)
    parts.append(
        f'  {_render_text_lines([title], x + 76, y + 46, t_size, 26, palette["text"], "bold")}'
    )
    parts.append(
        f'  <line x1="{x + 24:.1f}" y1="{y + 72:.1f}" x2="{x + w - 24:.1f}" y2="{y + 72:.1f}" '
        f'stroke="{palette["rule_light"]}" stroke-width="1"/>'
    )

    inner_top = y + 104
    inner_bottom = y + h - (64 if highlight else 20)
    inner_x = x + 24
    inner_w = w - 48

    if body_text:
        b_lines = wrap_text(body_text, inner_w, 19)
        max_lines = max(1, int((inner_bottom - inner_top) // 31))
        parts.append(
            f'  {_render_text_lines(b_lines[:max_lines], inner_x, inner_top + 6, 19, 31, palette["text"])}'
        )
    elif bullets:
        cur_y = inner_top
        font_sz = 18.5 if len(bullets) <= 3 else 17.0
        line_h = font_sz * 1.5
        item_gap = 18.0 if len(bullets) <= 3 else 12.0
        for idx, item in enumerate(bullets):
            if cur_y + line_h > inner_bottom:
                break
            head, body = _split_heading_body(item)
            if head:
                parts.append(
                    f'  <rect x="{inner_x:.1f}" y="{cur_y - font_sz * 0.72:.1f}" width="3.5" height="{font_sz * 0.90:.1f}" fill="{accent}"/>'
                )
                h_sz = _fit_single_line_font(head, inner_w - 16, font_sz + 0.5, 16)
                parts.append(
                    f'  {_render_text_lines([head], inner_x + 14, cur_y, h_sz, line_h, palette["text"], "bold")}'
                )
                cur_y += line_h - 1
                remaining = max(1, int((inner_bottom - cur_y) // line_h))
                b_lines = wrap_text(body, inner_w - 14, font_sz)[:remaining]
                parts.append(
                    f'  {_render_text_lines(b_lines, inner_x + 14, cur_y, font_sz, line_h, palette["muted"])}'
                )
                cur_y += len(b_lines) * line_h
            else:
                parts.append(
                    f'  <circle cx="{inner_x + 5:.1f}" cy="{cur_y - font_sz * 0.34:.1f}" r="3.5" fill="{accent}"/>'
                )
                remaining = max(1, int((inner_bottom - cur_y) // line_h))
                b_lines = wrap_text(item, inner_w - 20, font_sz)[:remaining]
                parts.append(
                    f'  {_render_text_lines(b_lines, inner_x + 18, cur_y, font_sz, line_h, palette["text"])}'
                )
                cur_y += len(b_lines) * line_h
            if idx < len(bullets) - 1 and cur_y + item_gap < inner_bottom:
                parts.append(
                    f'  <line x1="{inner_x:.1f}" y1="{cur_y - line_h * 0.55:.1f}" x2="{inner_x + inner_w:.1f}" y2="{cur_y - line_h * 0.55:.1f}" '
                    f'stroke="{palette["rule"]}" stroke-width="0.7" stroke-dasharray="3 3"/>'
                )
                cur_y += item_gap

    if highlight:
        bar_y = y + h - 54
        parts.append(
            f'  <rect x="{x + 18:.1f}" y="{bar_y:.1f}" width="{w - 36:.1f}" height="38" fill="{soft_bg}"/>'
        )
        hl_sz = _fit_single_line_font(highlight, w - 60, 17, 14.5)
        parts.append(
            f'  {_render_text_lines([highlight], x + w / 2, bar_y + 25, hl_sz, 20, accent, "bold", "middle")}'
        )

    parts.append("</g>")
    return "\n".join(parts)


def _render_toc(slide: SlideSpec, palette: dict[str, str]) -> str:
    items = slide.toc_items
    if not items:
        for i, b in enumerate(slide.bullets[:6], start=1):
            head, body = _split_heading_body(b)
            items.append({"num": f"{i:02d}", "title": head or b, "subtitle": body if head else ""})
    if not items:
        items = [{"num": "01", "title": "研究背景", "subtitle": "核心问题与研究动机"}]

    n = len(items)
    x0, y0, total_w, total_h = 36.0, 166.0, 1208.0, 468.0
    cols = 2 if n >= 4 else 1
    rows = (n + cols - 1) // cols
    col_gap = 72.0
    col_w = (total_w - col_gap * (cols - 1)) / cols
    row_h = min(156.0, total_h / max(1, rows))

    parts = [f'<g id="toc-grid" data-pptx-bounds="{int(x0)} {int(y0)} {int(total_w)} {int(rows * row_h)}">']
    for idx, item in enumerate(items[:6]):
        col = idx % cols if cols == 2 and n > 4 else idx // rows
        row = idx // cols if cols == 2 and n > 4 else idx % rows
        cx = x0 + col * (col_w + col_gap)
        ry = y0 + row * row_h
        num = item.get("num") or f"{idx + 1:02d}"
        title = item.get("title") or ""
        subtitle = item.get("subtitle") or ""

        parts.append(
            f'  {_render_text_lines([num], cx + 8, ry + 54, 40, 44, palette["primary"], "bold")}'
        )
        parts.append(
            f'  <line x1="{cx + 80:.1f}" y1="{ry + 20:.1f}" x2="{cx + 80:.1f}" y2="{ry + 68:.1f}" '
            f'stroke="{palette["rule"]}" stroke-width="1.4"/>'
        )
        t_sz = _fit_single_line_font(title, col_w - 104, 24, 18)
        parts.append(
            f'  {_render_text_lines([title], cx + 100, ry + 44, t_sz, 28, palette["text"], "bold")}'
        )
        if subtitle:
            sub_lines = wrap_text(subtitle, col_w - 104, 16.5)[:1]
            parts.append(
                f'  {_render_text_lines(sub_lines, cx + 100, ry + 72, 16.5, 22, palette["muted"])}'
            )
        parts.append(
            f'  <line x1="{cx:.1f}" y1="{ry + row_h - 14:.1f}" x2="{cx + col_w:.1f}" y2="{ry + row_h - 14:.1f}" '
            f'stroke="{palette["rule"]}" stroke-width="0.9"/>'
        )
    parts.append("</g>")
    return "\n".join(parts)


def _render_section(slide: SlideSpec, palette: dict[str, str]) -> str:
    chap = slide.chapter_num or "01"
    guide = slide.key_message or slide.subtitle or ""
    parts = [
        '<g id="section-hero" data-pptx-bounds="82 220 1116 320">',
        f'  <rect x="82" y="250" width="6" height="220" fill="{palette["primary"]}"/>',
        f'  {_render_text_lines([chap], 124, 344, 72, 76, palette["primary_mid"], "bold")}',
        f'  {_render_text_lines(wrap_text(slide.title, 820, 40)[:2], 270, 326, 40, 52, palette["primary"], "bold")}',
        f'  <line x1="270" y1="366" x2="1080" y2="366" stroke="{palette["rule"]}" stroke-width="1.2"/>',
    ]
    if guide:
        g_lines = wrap_text(guide, 800, 22)[:3]
        parts.append(
            f'  {_render_text_lines(g_lines, 270, 412, 22, 34, palette["muted"])}'
        )
    parts.append("</g>")
    return "\n".join(parts)


def _render_pillars(slide: SlideSpec, palette: dict[str, str]) -> str:
    cards: list[dict[str, str]] = []
    if slide.cards:
        cards = slide.cards[:3]
    else:
        for i, b in enumerate(slide.bullets[:3], start=1):
            head, body = _split_heading_body(b)
            cards.append({"badge": f"{i:02d}", "heading": head or f"要点 {i}", "body": body, "highlight": ""})
    n = max(1, len(cards))
    x0, y0, total_w, total_h = 36.0, 152.0, 1208.0, 464.0
    gap = 25.0
    col_w = (total_w - gap * (n - 1)) / n

    blocks: list[str] = []
    for i, card in enumerate(cards):
        is_emph = str(card.get("emphasis", "")).lower() in ("true", "1", "yes")
        accent = palette["emphasis"] if is_emph else palette["primary"]
        soft_bg = palette["emphasis_soft"] if is_emph else palette["primary_tint"]
        cx = x0 + i * (col_w + gap)
        blocks.append(
            _render_minimal_card(
                group_id=f"pillar-card-{i + 1}",
                x=cx,
                y=y0,
                w=col_w,
                h=total_h,
                num=str(card.get("badge") or f"{i + 1:02d}"),
                title=card.get("heading") or f"维度 {i + 1}",
                accent=accent,
                soft_bg=soft_bg,
                palette=palette,
                body_text=card.get("body") or "",
                highlight=card.get("highlight") or None,
            )
        )
    return "\n".join(blocks)


def _render_numbered_rows(slide: SlideSpec, palette: dict[str, str]) -> str:
    items = slide.bullets[:6]
    n = max(1, len(items))
    x0, y0, total_w, total_h = 36.0, 152.0, 1208.0, 464.0
    row_h = min(98.0, total_h / n)
    parts = [f'<g id="numbered-rows" data-pptx-bounds="{int(x0)} {int(y0)} {int(total_w)} {int(n * row_h)}">']

    for i, item in enumerate(items):
        ry = y0 + i * row_h
        head, body = _split_heading_body(item)
        parts.append(
            f'  <rect x="{x0:.1f}" y="{ry + 14:.1f}" width="44" height="38" fill="{palette["primary_tint"]}"/>'
        )
        parts.append(
            f'  {_render_text_lines([f"{i + 1:02d}"], x0 + 22, ry + 40, 19, 22, palette["primary"], "bold", "middle")}'
        )
        if head:
            h_sz = _fit_single_line_font(head, 230, 19.5, 16)
            parts.append(
                f'  {_render_text_lines([head], x0 + 64, ry + 39, h_sz, 24, palette["text"], "bold")}'
            )
            b_lines = wrap_text(body, total_w - 310, 18.5)[:2]
            start_y = ry + 39 if len(b_lines) == 1 else ry + 27
            parts.append(
                f'  {_render_text_lines(b_lines, x0 + 300, start_y, 18.5, 26, palette["muted"])}'
            )
        else:
            b_lines = wrap_text(item, total_w - 80, 19)[:2]
            start_y = ry + 39 if len(b_lines) == 1 else ry + 27
            parts.append(
                f'  {_render_text_lines(b_lines, x0 + 64, start_y, 19, 27, palette["text"])}'
            )
        if i < n - 1:
            parts.append(
                f'  <line x1="{x0:.1f}" y1="{ry + row_h - 6:.1f}" x2="{x0 + total_w:.1f}" y2="{ry + row_h - 6:.1f}" '
                f'stroke="{palette["rule"]}" stroke-width="0.9"/>'
            )
    parts.append("</g>")
    return "\n".join(parts)


def _render_two_column(slide: SlideSpec, palette: dict[str, str]) -> str:
    left_hl = slide.cards[0].get("highlight") if len(slide.cards) >= 1 else None
    right_hl = slide.cards[1].get("highlight") if len(slide.cards) >= 2 else None

    left_accent = palette["emphasis"] if slide.left_emphasis else palette["primary"]
    left_soft = palette["emphasis_soft"] if slide.left_emphasis else palette["primary_tint"]
    # Calm monochromatic contrast: primary on left, neutral slate on right (crimson ONLY if opted in!)
    right_accent = palette["emphasis"] if slide.right_emphasis else palette["muted"]
    right_soft = palette["emphasis_soft"] if slide.right_emphasis else palette["surface"]

    left = _render_minimal_card(
        group_id="left-evidence-panel",
        x=36,
        y=152,
        w=588,
        h=464,
        num="01",
        title=slide.left_title or "核心观察与方法",
        accent=left_accent,
        soft_bg=left_soft,
        palette=palette,
        bullets=slide.left_bullets,
        highlight=left_hl,
    )
    right = _render_minimal_card(
        group_id="right-evidence-panel",
        x=656,
        y=152,
        w=588,
        h=464,
        num="02",
        title=slide.right_title or "对比发现与局限",
        accent=right_accent,
        soft_bg=right_soft,
        palette=palette,
        bullets=slide.right_bullets,
        highlight=right_hl,
    )
    return f"{left}\n{right}"


def _render_roadmap(slide: SlideSpec, palette: dict[str, str]) -> str:
    steps = slide.cards[:4]
    if not steps:
        for i, b in enumerate(slide.bullets[:4], start=1):
            head, body = _split_heading_body(b)
            steps.append({"badge": f"STEP 0{i}", "heading": head or f"阶段 {i}", "body": body, "highlight": ""})
    n = max(1, len(steps))
    x0, y0, total_w, total_h = 36.0, 162.0, 1208.0, 444.0
    arrow_gap = 32.0
    card_w = (total_w - arrow_gap * (n - 1)) / n

    parts: list[str] = []
    for i, step in enumerate(steps):
        cx = x0 + i * (card_w + arrow_gap)
        badge = step.get("badge") or f"STEP 0{i + 1}"
        heading = step.get("heading") or f"阶段 {i + 1}"
        body = step.get("body") or ""
        highlight = step.get("highlight") or ""

        parts.append(
            f'<g id="roadmap-step-{i + 1}" data-pptx-bounds="{int(cx)} {int(y0)} {int(card_w)} {int(total_h)}">'
        )
        parts.append(
            f'  <rect x="{cx:.1f}" y="{y0:.1f}" width="{card_w:.1f}" height="{total_h:.1f}" '
            f'fill="{palette["paper"]}" stroke="{palette["rule"]}" stroke-width="1"/>'
        )
        parts.append(
            f'  <rect x="{cx:.1f}" y="{y0:.1f}" width="{card_w:.1f}" height="44" fill="{palette["primary"]}"/>'
        )
        parts.append(
            f'  {_render_text_lines([badge], cx + card_w / 2, y0 + 29, 17.5, 22, "#FFFFFF", "bold", "middle")}'
        )
        h_size = _fit_single_line_font(heading, card_w - 32, 21.5, 17)
        parts.append(
            f'  {_render_text_lines([heading], cx + 18, y0 + 94, h_size, 28, palette["text"], "bold")}'
        )
        parts.append(
            f'  <line x1="{cx + 18:.1f}" y1="{y0 + 112:.1f}" x2="{cx + card_w - 18:.1f}" y2="{y0 + 112:.1f}" '
            f'stroke="{palette["rule"]}" stroke-width="0.9"/>'
        )
        b_lines = wrap_text(body, card_w - 36, 18.0)[:6]
        parts.append(
            f'  {_render_text_lines(b_lines, cx + 18, y0 + 148, 18.0, 29, palette["muted"])}'
        )
        if highlight:
            parts.append(
                f'  <rect x="{cx + 14:.1f}" y="{y0 + total_h - 58:.1f}" width="{card_w - 28:.1f}" height="42" fill="{palette["primary_soft"]}"/>'
            )
            hl_sz = _fit_single_line_font(highlight, card_w - 44, 16, 14)
            parts.append(
                f'  {_render_text_lines([highlight], cx + card_w / 2, y0 + total_h - 31, hl_sz, 20, palette["primary"], "bold", "middle")}'
            )
        parts.append("</g>")

        if i < n - 1:
            ax = cx + card_w + 5
            ay = y0 + total_h / 2 - 14
            aw, ah = 24, 28
            pts = (
                f"{ax:.1f},{ay + ah * 0.25:.1f} "
                f"{ax + aw * 0.55:.1f},{ay + ah * 0.25:.1f} "
                f"{ax + aw * 0.55:.1f},{ay:.1f} "
                f"{ax + aw:.1f},{ay + ah * 0.5:.1f} "
                f"{ax + aw * 0.55:.1f},{ay + ah:.1f} "
                f"{ax + aw * 0.55:.1f},{ay + ah * 0.75:.1f} "
                f"{ax:.1f},{ay + ah * 0.75:.1f}"
            )
            parts.append(
                f'<g id="roadmap-arrow-{i + 1}" data-pptx-bounds="{ax:.0f} {ay:.0f} {aw} {ah}">'
            )
            parts.append(f'  <polygon points="{pts}" fill="{palette["rule"]}"/>')
            parts.append("</g>")
    return "\n".join(parts)


def _render_native_table_stub(slide: SlideSpec, palette: dict[str, str]) -> str:
    headers = slide.table_headers or ["文献", "期刊", "核心结论"]
    rows = slide.table_rows or []
    col_count = len(headers)
    weights = (
        slide.column_widths
        if (slide.column_widths and len(slide.column_widths) == col_count)
        else [1.0] * col_count
    )
    spec: dict[str, Any] = {
        "key": "comparison-matrix",
        "type": "record_table",
        "frame": {"x": 36, "y": 156, "width": 1208, "height": 456},
        "native": True,
        "font_size": 16,
        "headers": headers,
        "rows": rows,
        "header_rows": 1,
        "column_widths": weights,
        "theme": {
            "bg": palette["paper"],
            "surface": palette["surface"],
            "text": palette["text"],
            "secondary_text": palette["muted"],
            "accent": palette["primary"],
            "border": palette["rule"],
            "font_family": "Microsoft YaHei, Arial",
        },
    }
    spec_json = html.escape(json.dumps(spec, ensure_ascii=False), quote=False)
    return (
        '<g id="comparison-matrix" data-pptx-visual-spec="1">\n'
        f'  <metadata type="application/json">{spec_json}</metadata>\n'
        "</g>"
    )


def _render_references(slide: SlideSpec, palette: dict[str, str]) -> str:
    refs = slide.bullets[:6]
    n = max(1, len(refs))
    x0, y0, total_w, total_h = 36.0, 160.0, 1208.0, 456.0
    row_h = min(144.0, total_h / n)
    font_sz = 17.5 if n <= 4 else 16.0
    line_h = font_sz * 1.52

    parts = [f'<g id="verified-references" data-pptx-bounds="{int(x0)} {int(y0)} {int(total_w)} {int(n * row_h)}">']
    for i, ref in enumerate(refs):
        ry = y0 + i * row_h
        clean_ref = re.sub(r"^\[\d+\]\s*", "", ref.strip())
        parts.append(
            f'  <rect x="{x0:.1f}" y="{ry + 14:.1f}" width="44" height="32" fill="{palette["primary_tint"]}"/>'
        )
        parts.append(
            f'  {_render_text_lines([f"[{i + 1}]"], x0 + 22, ry + 36, 16.5, 20, palette["primary"], "bold", "middle")}'
        )
        max_lines = max(1, int((row_h - 24) // line_h))
        ref_lines = wrap_text(clean_ref, total_w - 72, font_sz)[:max_lines]
        parts.append(
            f'  {_render_text_lines(ref_lines, x0 + 62, ry + 36, font_sz, line_h, palette["text"])}'
        )
        if i < n - 1:
            parts.append(
                f'  <line x1="{x0:.1f}" y1="{ry + row_h - 8:.1f}" x2="{x0 + total_w:.1f}" y2="{ry + row_h - 8:.1f}" '
                f'stroke="{palette["rule_light"]}" stroke-width="1"/>'
            )
    parts.append("</g>")
    return "\n".join(parts)


def _render_cover(
    slide: SlideSpec,
    institution: InstitutionProfile,
    palette: dict[str, str],
) -> str:
    """Centered dignified academic cover without boxy clutter."""
    eyebrow = slide.section_label or "学术文献汇报  ·  ACADEMIC REPORT"
    title_sz = _fit_single_line_font(slide.title, 1140, 54, 34)
    sub_text = slide.subtitle or ""
    sub_sz = _fit_single_line_font(sub_text, 1080, 25, 18)

    meta_parts: list[str] = []
    presenter = slide.author or institution.presenter
    if presenter:
        meta_parts.append(f"汇报人：{presenter}")
    if institution.advisor and not slide.author:
        meta_parts.append(f"指导教师：{institution.advisor}")
    date_str = slide.date or datetime.now().strftime("%Y年%m月")
    meta_parts.append(date_str)
    meta_line = "   |   ".join(meta_parts)

    parts = [
        '<g id="cover-hero" data-pptx-bounds="70 190 1140 340">',
        f'  {_render_text_lines([eyebrow], 640, 218, 17, 22, palette["primary"], "bold", "middle", FONT_SANS, 4.0)}',
        f'  {_render_text_lines([slide.title], 640, 304, title_sz, 60, palette["text"], "bold", "middle")}',
    ]
    if sub_text:
        parts.append(
            f'  {_render_text_lines([sub_text], 640, 362, sub_sz, 32, palette["muted"], "normal", "middle")}'
        )
    parts.append(
        f'  <rect x="568" y="406" width="144" height="3.5" fill="{palette["primary"]}"/>'
    )
    parts.append(
        f'  {_render_text_lines([meta_line], 640, 496, _fit_single_line_font(meta_line, 1040, 21, 16), 28, palette["text"], "normal", "middle")}'
    )
    parts.append("</g>")
    return "\n".join(parts)


def _render_closing(
    slide: SlideSpec,
    institution: InstitutionProfile,
    palette: dict[str, str],
) -> str:
    main_text = slide.subtitle or "感谢聆听 · 敬请批评指正"
    main_sz = _fit_single_line_font(main_text, 1020, 46, 30)
    parts = [
        '<g id="closing-hero" data-pptx-bounds="120 270 1040 165">',
        f'  {_render_text_lines([main_text], 640, 330, main_sz, 52, palette["primary"], "bold", "middle")}',
        f'  <rect x="560" y="365" width="160" height="2.5" fill="{palette["primary"]}"/>',
        f'  {_render_text_lines(["THANK YOU FOR YOUR ATTENTION & FEEDBACK"], 640, 412, 20, 26, palette["muted"], "normal", "middle")}',
        "</g>",
    ]

    meta_items: list[str] = []
    presenter = slide.author or institution.presenter
    if presenter:
        meta_items.append(f"汇报人：{presenter}")
    if institution.advisor:
        meta_items.append(f"指导教师：{institution.advisor}")
    contact = slide.contact_info or institution.contact
    if contact:
        meta_items.append(contact)
    if meta_items:
        meta_line = "   |   ".join(meta_items)
        parts.extend(
            [
                '<g id="closing-meta" data-pptx-bounds="260 472 760 54">',
                f'  <rect x="260" y="472" width="760" height="54" fill="{palette["surface"]}" stroke="{palette["rule_light"]}" stroke-width="1"/>',
                f'  {_render_text_lines([meta_line], 640, 506, _fit_single_line_font(meta_line, 720, 17.5, 14.5), 22, palette["text"], "normal", "middle")}',
                "</g>",
            ]
        )
    return "\n".join(parts)


def _apply_placeholder_values(
    template_svg: str,
    values: dict[str, str],
    font_adjustments: dict[str, float] | None = None,
) -> str:
    svg = template_svg.lstrip("\ufeff")
    if 'lang="' not in svg.split(">", 1)[0]:
        svg = svg.replace("<svg ", '<svg lang="zh-CN" ', 1)

    for key, val in values.items():
        svg = svg.replace(f"{{{{{key}}}}}", _esc(val))
    svg = _PLACEHOLDER_RE.sub("", svg)

    if font_adjustments:
        for elem_id, new_size in font_adjustments.items():
            pattern = re.compile(
                rf'(<text\b[^>]*\bid="{re.escape(elem_id)}"[^>]*\bfont-size=")([0-9.]+)(")'
            )
            svg = pattern.sub(rf"\g<1>{new_size:.1f}\g<3>", svg)
    return svg


def render_template_slide_svg(
    slide: SlideSpec,
    slide_index: int,
    total_slides: int,
    template_dir: Path | None = None,
    institution: InstitutionProfile | None = None,
    logo_asset: _LogoAsset | None = None,
    progress_steps: list[tuple[int, str]] | None = None,
) -> str:
    """Render a SlideSpec onto the restrained Tsinghua-style 16:9 academic SVG master."""
    del template_dir  # Self-contained flat 16:9 SVG master (no external chrome artifacts)
    inst = institution or InstitutionProfile()
    palette = build_academic_palette(inst.primary_color)

    if slide.layout == "cover":
        body_xml = _render_cover(slide, inst, palette)
        top_xml = _render_brand_top_bar(inst, palette, logo_asset)
    elif slide.layout == "closing":
        body_xml = _render_closing(slide, inst, palette)
        top_xml = _render_brand_top_bar(inst, palette, logo_asset)
    else:
        top_xml = _render_content_top_bar(
            slide_index=slide_index,
            progress_steps=progress_steps or [],
            title=slide.title,
            inst=inst,
            palette=palette,
            logo_asset=logo_asset,
        )
        if slide.layout == "toc":
            body_xml = _render_toc(slide, palette)
        elif slide.layout == "section":
            body_xml = _render_section(slide, palette)
        elif slide.layout == "pillars" or (
            slide.layout == "bullets" and (slide.cards or 1 <= len(slide.bullets) <= 3)
        ):
            body_xml = _render_pillars(slide, palette)
        elif slide.layout == "bullets":
            body_xml = _render_numbered_rows(slide, palette)
        elif slide.layout == "two_column":
            body_xml = _render_two_column(slide, palette)
        elif slide.layout == "comparison_table":
            body_xml = _render_native_table_stub(slide, palette)
        elif slide.layout == "roadmap":
            body_xml = _render_roadmap(slide, palette)
        elif slide.layout == "references":
            body_xml = _render_references(slide, palette)
        else:
            body_xml = _render_numbered_rows(slide, palette)

    bottom_xml = _render_bottom_bar(slide_index, total_slides, inst, palette)
    return "\n".join(
        [
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">',
            '  <rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/>',
            top_xml,
            body_xml,
            bottom_xml,
            "</svg>",
        ]
    )


def _safe_slug(name: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", name.strip()).strip("_")
    return cleaned[:48] or "meeting_deck"


def build_source_markdown(
    papers: list[Paper],
    topic: str,
    mode: str,
    extracted_pdfs: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Build structured Markdown dossier containing comparison matrix, excerpts, and citations."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# 组会文献汇报素材包 / Group Meeting Dossier: {topic}",
        "",
        f"- **模式 / Mode**: `{mode}`",
        f"- **生成时间 / Generated**: {now_str}",
        f"- **文献数量 / Papers**: {len(papers)}",
        "",
        "## 1. 文献总览与横向对比表 / Literature Overview Matrix",
        "",
        "| # | 标题 / Title | 作者 / Authors | 年份 | 期刊 / Venue | 被引 | OA | DOI / ID |",
        "| :---: | :--- | :--- | :---: | :--- | :---: | :---: | :--- |",
    ]
    for idx, p in enumerate(papers, start=1):
        authors = ", ".join(a.name for a in p.authors[:2])
        if len(p.authors) > 2:
            authors += " et al."
        ident = p.doi or p.source_ids.get("arxiv") or p.source_ids.get("openalex") or "N/A"
        oa_label = "Yes" if p.is_open_access else "No"
        cited = str(p.citation_count) if p.citation_count is not None else "-"
        lines.append(
            f"| {idx} | {p.title.replace('|', '/')} | {authors or '-'} | "
            f"{p.year or '-'} | {(p.venue or '-').replace('|', '/')} | {cited} | {oa_label} | `{ident}` |"
        )

    lines.extend(["", "## 2. 逐篇详情与正文摘录 / Paper Details & Excerpts", ""])
    extracted_map = extracted_pdfs or {}
    for idx, p in enumerate(papers, start=1):
        ident = p.doi or p.source_ids.get("arxiv") or p.source_ids.get("openalex") or f"paper_{idx}"
        lines.append(f"### [{idx}] {p.title}")
        lines.append(f"- **DOI / ID**: `{ident}`")
        if p.authors:
            lines.append(f"- **Authors**: {', '.join(a.name for a in p.authors)}")
        if p.venue or p.year:
            lines.append(f"- **Venue / Year**: {p.venue or 'Unknown'} ({p.year or 'n.d.'})")
        if p.publisher:
            lines.append(f"- **Publisher**: {p.publisher}")
        if p.citation_count is not None:
            lines.append(f"- **Citations**: {p.citation_count}")
        if p.oa_url or p.pdf_url:
            lines.append(f"- **OA / PDF**: {p.pdf_url or p.oa_url}")
        if p.journal_tags:
            lines.append(f"- **Custom Tags**: {', '.join(p.journal_tags)}")
        lines.append("")
        lines.append("#### Abstract")
        lines.append(p.abstract or "_No abstract available from upstream metadata._")
        lines.append("")

        pdf_info = extracted_map.get(ident) or (extracted_map.get(p.doi) if p.doi else None)
        if pdf_info and pdf_info.get("text"):
            lines.append(
                f"#### Extracted OA PDF Text ({pdf_info.get('pages_extracted', 0)}"
                f"/{pdf_info.get('total_pages', 0)} pages)"
            )
            lines.append(pdf_info["text"])
            lines.append("")

    lines.extend(["## 3. 核验引文 / Verified Citations", "", "### GB/T 7714-2015", ""])
    for idx, p in enumerate(papers, start=1):
        lines.append(format_gbt7714(p, index=idx))

    lines.extend(["", "### BibTeX", "", "```bibtex"])
    for p in papers:
        lines.append(format_bibtex(p))
        lines.append("")
    lines.extend(["```", ""])
    return "\n".join(lines)


def _stage_logo_asset(logo_path: str | None, work_dir: Path) -> _LogoAsset | None:
    if not logo_path:
        return None
    src = Path(logo_path)
    if not src.is_file():
        return None
    from PIL import Image

    suffix = src.suffix.lower() or ".png"
    images_dir = work_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    dest = images_dir / f"institution_logo{suffix}"
    shutil.copy2(src, dest)
    with Image.open(dest) as img:
        w, h = img.size
    return _LogoAsset(rel_href=f"../images/{dest.name}", width_px=w, height_px=h)


def default_institution_from_settings(settings: Settings) -> InstitutionProfile:
    """Build default InstitutionProfile from environment settings (defaults to Tsinghua)."""
    univ = settings.university or "清华大学"
    default_logo = (
        str(settings.logo_path)
        if settings.logo_path
        else (str(_DEFAULT_EMBLEM_PATH) if univ == "清华大学" and _DEFAULT_EMBLEM_PATH.is_file() else None)
    )
    return InstitutionProfile(
        university=univ,
        university_en="Tsinghua University" if univ == "清华大学" else None,
        department=settings.department,
        motto=settings.motto if settings.motto is not None else "自强不息 · 厚德载物",
        logo_path=default_logo,
        primary_color=settings.primary_color,
        presenter=settings.presenter,
        advisor=settings.advisor,
        contact=settings.contact,
    )


_IN_PROCESS_SCRIPT_LOCK = threading.Lock()


def _run_script_in_process(script: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Execute a ppt-master CLI script inside the current Python interpreter (frozen EXE safe)."""
    scripts_dir = str(script.parent)
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    returncode = 0
    with _IN_PROCESS_SCRIPT_LOCK:
        old_argv = sys.argv
        old_path = list(sys.path)
        try:
            sys.argv = [str(script), *args]
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                try:
                    runpy.run_path(str(script), run_name="__main__")
                except SystemExit as exc:
                    code = exc.code
                    if code is None:
                        returncode = 0
                    elif isinstance(code, int):
                        returncode = code
                    else:
                        stderr_buf.write(f"{code}\n")
                        returncode = 1
                except Exception as exc:  # noqa: BLE001
                    stderr_buf.write(f"{type(exc).__name__}: {exc}\n")
                    returncode = 1
        finally:
            sys.argv = old_argv
            sys.path[:] = old_path
    return subprocess.CompletedProcess(
        args=[str(script), *args],
        returncode=returncode,
        stdout=stdout_buf.getvalue(),
        stderr=stderr_buf.getvalue(),
    )


class PPTMasterBridge:
    """Orchestrates restrained template-based SVG generation and zero-clutter PPTX compilation."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _scripts_dir(self) -> Path:
        engine_dir = self._settings.resolve_ppt_master_dir()
        if engine_dir is None:
            raise RuntimeError(
                "ppt-master engine not found. Clone it into engines/ppt-master or set "
                "OPENSCHOLAR_PPT_MASTER_DIR:\n"
                "  git clone --depth 1 https://github.com/hugohe3/ppt-master.git engines/ppt-master"
            )
        return engine_dir / "skills" / "ppt-master" / "scripts"

    def find_svg_to_pptx_script(self) -> Path:
        return self._scripts_dir() / "svg_to_pptx.py"

    def resolve_template_root(self, template: str = "grant_defense") -> Path:
        engine_dir = self._settings.resolve_ppt_master_dir()
        if engine_dir is None:
            raise RuntimeError("ppt-master engine not found.")
        root = engine_dir / "skills" / "ppt-master" / "templates" / "decks" / template
        if not (root / "templates").is_dir():
            raise FileNotFoundError(f"Template deck not found: {root}")
        return root

    def prepare_meeting_dossier(
        self,
        papers: list[Paper],
        topic: str,
        mode: str = "paper_reading",
        output_dir: Path | None = None,
        extracted_pdfs: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        source_md = build_source_markdown(papers, topic, mode, extracted_pdfs=extracted_pdfs)
        result: dict[str, Any] = {
            "topic": topic,
            "mode": mode,
            "papers_count": len(papers),
            "pdfs_extracted": len(extracted_pdfs or {}),
            "source_markdown": source_md,
        }
        if output_dir is not None:
            project_dir = output_dir.resolve()
            project_dir.mkdir(parents=True, exist_ok=True)
            source_path = project_dir / "source.md"
            source_path.write_text(source_md, encoding="utf-8")
            result["project_dir"] = str(project_dir)
            result["source_md_path"] = str(source_path)
        return result

    def _run_script(self, script_name: str, args: list[str], label: str) -> subprocess.CompletedProcess[str]:
        script = self._scripts_dir() / script_name
        if getattr(sys, "frozen", False):
            proc = _run_script_in_process(script, args)
        else:
            proc = subprocess.run(
                [sys.executable, str(script), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        if proc.returncode != 0:
            raise RuntimeError(
                f"ppt-master {label} failed (exit {proc.returncode}):\n"
                f"STDOUT: {proc.stdout[-1500:]}\nSTDERR: {proc.stderr[-1500:]}"
            )
        return proc

    def _compile_workspace(
        self,
        work_dir: Path,
        target_pptx: Path,
        include_notes: bool = True,
        table_line_color: str | None = None,
    ) -> dict[str, Any]:
        work_dir = work_dir.resolve()
        target_pptx = target_pptx.resolve()
        target_pptx.parent.mkdir(parents=True, exist_ok=True)
        svg_dir = work_dir / "svg_output"
        svg_paths = sorted(svg_dir.glob("*.svg"))
        if not svg_paths:
            raise FileNotFoundError(f"No SVG slides found in {svg_dir}")

        has_visual_specs = False
        for svg_path in svg_paths:
            content = svg_path.read_text(encoding="utf-8")
            ET.fromstring(content)
            if "data-pptx-visual-spec" in content:
                has_visual_specs = True

        if has_visual_specs:
            self._run_script("data_visual_svg.py", ["expand", str(work_dir)], "data_visual_svg.py expand")

        checker_script = self._scripts_dir() / "svg_quality_checker.py"
        if checker_script.is_file():
            self._run_script(
                "svg_quality_checker.py",
                [
                    str(work_dir),
                    "--quick-generate",
                    "--canonical-authoring",
                    "--stage",
                    "final",
                    "--receipt",
                    "json",
                ],
                "svg_quality_checker.py",
            )

        compile_args = [
            str(work_dir),
            "-o",
            str(target_pptx),
            "-f",
            "ppt169",
            "--quick-generate",
            "--native-charts-and-tables",
        ]
        if not include_notes:
            compile_args.append("--no-notes")
        proc = self._run_script("svg_to_pptx.py", compile_args, "svg_to_pptx.py")

        if not target_pptx.is_file():
            raise RuntimeError(f"Expected output PPTX was not created: {target_pptx}")

        _apply_three_line_table_style(
            target_pptx,
            line_color=table_line_color or self._settings.primary_color,
        )

        metrics = inspect_pptx(target_pptx)
        return {
            "pptx_path": str(target_pptx),
            "stdout_tail": proc.stdout[-500:].strip(),
            **metrics,
        }

    def build_pptx(
        self,
        slides: list[SlideSpec],
        output_path: Path,
        template: str = "grant_defense",
        include_notes: bool = True,
        institution: InstitutionProfile | None = None,
        keep_intermediate_dir: Path | None = None,
    ) -> dict[str, Any]:
        """Build ONE clean final .pptx using restrained scientific colors & school branding."""
        if not slides:
            raise ValueError("At least one slide is required.")

        inst = institution or default_institution_from_settings(self._settings)
        palette = build_academic_palette(inst.primary_color)
        template_root = self.resolve_template_root(template)
        template_svg_dir = template_root / "templates"

        def _execute(work_dir: Path) -> dict[str, Any]:
            svg_dir = work_dir / "svg_output"
            notes_dir = work_dir / "notes"
            svg_dir.mkdir(parents=True, exist_ok=True)
            notes_dir.mkdir(parents=True, exist_ok=True)

            self._run_script(
                "apply_template.py",
                [str(work_dir), "--root", str(template_root), "--skip-validation"],
                "apply_template.py",
            )

            # Re-skin installed template prototypes in-place so Master/Layouts match school color
            installed_tpl_dir = work_dir / "templates"
            if installed_tpl_dir.is_dir():
                for tpl_svg in installed_tpl_dir.glob("*.svg"):
                    tpl_svg.write_text(
                        _recolor_template_svg(tpl_svg.read_text(encoding="utf-8"), palette),
                        encoding="utf-8",
                    )

            logo_path = inst.logo_path
            if (
                logo_path == "bundled:tsinghua"
                or (logo_path is None and inst.university == "清华大学")
            ) and _DEFAULT_EMBLEM_PATH.is_file():
                logo_path = str(_DEFAULT_EMBLEM_PATH)
            elif not logo_path:
                logo_path = None
            logo_asset = _stage_logo_asset(logo_path, work_dir)
            progress_steps = _build_progress_steps(slides)

            total = len(slides)
            for idx, slide in enumerate(slides, start=1):
                slug = _safe_slug(slide.layout)
                stem = f"{idx:02d}_{slug}"
                svg_content = render_template_slide_svg(
                    slide,
                    slide_index=idx,
                    total_slides=total,
                    template_dir=template_svg_dir,
                    institution=inst,
                    logo_asset=logo_asset,
                    progress_steps=progress_steps,
                )
                ET.fromstring(svg_content)
                (svg_dir / f"{stem}.svg").write_text(svg_content, encoding="utf-8")

                if slide.notes and slide.notes.strip():
                    (notes_dir / f"{stem}.md").write_text(
                        slide.notes.strip() + "\n",
                        encoding="utf-8",
                    )

            compiled = self._compile_workspace(
                work_dir=work_dir,
                target_pptx=output_path,
                include_notes=include_notes,
                table_line_color=palette["primary"],
            )
            compiled["template"] = template
            compiled["primary_color"] = palette["primary"]
            compiled["logo_embedded"] = logo_asset is not None
            return compiled

        if keep_intermediate_dir is not None:
            keep_dir = keep_intermediate_dir.resolve()
            keep_dir.mkdir(parents=True, exist_ok=True)
            res = _execute(keep_dir)
            res["intermediate_dir"] = str(keep_dir)
            return res

        with tempfile.TemporaryDirectory(prefix="openscholar_ppt_") as tmp_dir:
            return _execute(Path(tmp_dir))

    def compile_pptx(
        self,
        project_dir: Path,
        output_path: Path | None = None,
        include_notes: bool = True,
    ) -> dict[str, Any]:
        target_pptx = (
            output_path.resolve()
            if output_path is not None
            else project_dir.resolve() / f"{_safe_slug(project_dir.name)}.pptx"
        )
        return self._compile_workspace(project_dir, target_pptx, include_notes=include_notes)


def _set_cell_border(tc_pr: Any, edge: str, width_emu: int | None, color_hex: str) -> None:
    """Set or clear a single border edge (lnL, lnR, lnT, lnB) on a DrawingML table cell."""
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls, qn

    for existing in tc_pr.findall(qn(f"a:{edge}")):
        tc_pr.remove(existing)
    if width_emu is None:
        xml = f'<a:{edge} {nsdecls("a")} w="0"><a:noFill/></a:{edge}>'
    else:
        hex_val = color_hex.lstrip("#").upper()
        xml = (
            f'<a:{edge} {nsdecls("a")} w="{width_emu}" cap="flat" cmpd="sng" algn="ctr">'
            f'<a:solidFill><a:srgbClr val="{hex_val}"/></a:solidFill>'
            f'</a:{edge}>'
        )
    tc_pr.append(parse_xml(xml))


def _apply_three_line_table_style(pptx_path: Path, line_color: str = "#660874") -> None:
    """Style all native PowerPoint tables in pptx_path as academic three-line tables (三线表)."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.oxml.ns import qn

    color = line_color.strip() if _HEX_COLOR_RE.match((line_color or "").strip()) else "#660874"
    prs = Presentation(str(pptx_path))
    modified = False

    def _walk_tables(shapes: Any) -> list[Any]:
        found: list[Any] = []
        for shp in shapes:
            if getattr(shp, "has_table", False):
                found.append(shp.table)
            sub = getattr(shp, "shapes", None)
            if sub is not None:
                found.extend(_walk_tables(sub))
        return found

    for slide in prs.slides:
        for tbl in _walk_tables(slide.shapes):
            modified = True
            tbl_pr = tbl._tbl.tblPr
            if tbl_pr is not None:
                for attr in ("firstRow", "bandRow", "bandCol", "firstCol", "lastCol", "lastRow"):
                    tbl_pr.set(attr, "0")
                for style_el in tbl_pr.findall(qn("a:tableStyleId")):
                    tbl_pr.remove(style_el)

            nrows = len(tbl.rows)
            for r_idx, row in enumerate(tbl.rows):
                for cell in row.cells:
                    cell.fill.background()
                    tc_pr = cell._tc.get_or_add_tcPr()
                    _set_cell_border(tc_pr, "lnL", None, color)
                    _set_cell_border(tc_pr, "lnR", None, color)
                    _set_cell_border(tc_pr, "lnT", 19050 if r_idx == 0 else None, color)
                    if r_idx == 0:
                        _set_cell_border(tc_pr, "lnB", 9525, color)
                        for p in cell.text_frame.paragraphs:
                            for run in p.runs:
                                run.font.bold = True
                                run.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)
                    elif r_idx == nrows - 1:
                        _set_cell_border(tc_pr, "lnB", 19050, color)
                    else:
                        _set_cell_border(tc_pr, "lnB", None, color)

    if modified:
        prs.save(str(pptx_path))


def _count_shapes_recursive(shapes: Any) -> tuple[int, int, int]:
    total = 0
    text_shapes = 0
    table_count = 0
    for shape in shapes:
        total += 1
        if getattr(shape, "has_table", False):
            table_count += 1
        sub_shapes = getattr(shape, "shapes", None)
        if sub_shapes is not None:
            sub_total, sub_text, sub_tables = _count_shapes_recursive(sub_shapes)
            total += sub_total
            text_shapes += sub_text
            table_count += sub_tables
        elif getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
            text_shapes += 1
    return total, text_shapes, table_count


def inspect_pptx(pptx_path: Path) -> dict[str, Any]:
    """Inspect a generated PPTX file via python-pptx to verify master, tables, shapes, and notes."""
    from pptx import Presentation

    prs = Presentation(str(pptx_path))
    slides_info: list[dict[str, Any]] = []
    total_shapes = 0
    total_text_shapes = 0
    total_tables = 0
    notes_present = 0

    for idx, slide in enumerate(prs.slides, start=1):
        shape_count, text_shapes, table_count = _count_shapes_recursive(slide.shapes)
        has_note = False
        if slide.has_notes_slide:
            has_note = bool(slide.notes_slide.notes_text_frame.text.strip())
        total_shapes += shape_count
        total_text_shapes += text_shapes
        total_tables += table_count
        if has_note:
            notes_present += 1
        slides_info.append(
            {
                "slide": idx,
                "layout": slide.slide_layout.name,
                "shapes": shape_count,
                "text_shapes": text_shapes,
                "tables": table_count,
                "has_notes": has_note,
            }
        )

    master_names = [m.name or "Master" for m in prs.slide_masters]
    return {
        "file_size_bytes": pptx_path.stat().st_size,
        "slide_count": len(prs.slides),
        "masters": master_names,
        "total_shapes": total_shapes,
        "total_text_shapes": total_text_shapes,
        "native_table_count": total_tables,
        "slides_with_notes": notes_present,
        "slides_detail": slides_info,
    }
