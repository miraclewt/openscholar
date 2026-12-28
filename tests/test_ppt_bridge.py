"""Tests for restrained monochromatic academic template, branding, logo, and native tables."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image
from pptx import Presentation

from openscholar_mcp.config import Settings
from openscholar_mcp.core.models import Author, Paper
from openscholar_mcp.core.ppt_bridge import (
    InstitutionProfile,
    PPTMasterBridge,
    SlideSpec,
    build_academic_palette,
    render_template_slide_svg,
    wrap_text,
)


def test_wrap_text_cjk_and_latin() -> None:
    lines = wrap_text(
        "固态锂电池热失控机理与Thermal Safety评估模型研究",
        max_width_px=260,
        font_size=18,
    )
    assert len(lines) >= 2
    assert all(line.strip() for line in lines)


def test_academic_palette_monochromatic_recolor() -> None:
    pal = build_academic_palette("#660874")
    assert pal["primary"] == "#660874"
    assert pal["paper"] == "#FFFFFF"
    assert pal["emphasis"] == "#B5121B"
    fallback = build_academic_palette("not-a-color")
    assert fallback["primary"] == "#00578D"


def test_render_all_universal_academic_layouts_and_custom_school_color() -> None:
    settings = Settings()
    if settings.resolve_ppt_master_dir() is None:
        pytest.skip("engines/ppt-master not installed")
    bridge = PPTMasterBridge(settings)
    tpl_dir = bridge.resolve_template_root("grant_defense") / "templates"

    inst = InstitutionProfile(
        university="示例大学",
        department="能源与动力工程学院",
        motto="求真务实 · 止于至善",
        primary_color="#660874",
        show_logo_placeholder=True,
        presenter="张三",
        advisor="李四 教授",
        contact="zhangsan@example.edu.cn",
    )

    slides = [
        SlideSpec(
            layout="cover",
            title="固态锂电池热安全性调研",
            subtitle="MDPI 与 arXiv 前沿文献精读汇报",
            cards=[
                {"badge": "01", "heading": "检索文献", "body": "纳入 3 篇核验文献", "highlight": "DOI 可溯源"},
                {"badge": "02", "heading": "核心方法", "body": "热预测建模与应力退化", "highlight": "多工况对比"},
                {"badge": "03", "heading": "产出形式", "body": "原生可编辑 PPTX 与表格", "highlight": "即讲即用"},
            ],
        ),
        SlideSpec(
            layout="toc",
            title="汇报目录",
            toc_items=[
                {"num": "01", "title": "研究背景", "subtitle": "核心问题与研究痛点"},
                {"num": "02", "title": "文献精读", "subtitle": "重点论文对比"},
                {"num": "03", "title": "横向矩阵", "subtitle": "多维指标汇总"},
                {"num": "04", "title": "推进计划", "subtitle": "后续研究路线"},
            ],
        ),
        SlideSpec(
            layout="section",
            chapter_num="01",
            title="研究背景与核心问题",
            key_message="为什么极端工况下的热失控预测仍亟待突破？",
        ),
        SlideSpec(
            layout="pillars",
            title="核心科学问题拆解",
            cards=[
                {"badge": "01", "heading": "产热耦合", "body": "快充与高温诱发局部热点。", "highlight": "风险放大"},
                {"badge": "02", "heading": "表征局限", "body": "单点实验难覆盖全生命周期。", "highlight": "数据稀缺"},
                {"badge": "03", "heading": "工程挑战", "body": "边缘在线预警要求低延迟。", "highlight": "实时性"},
            ],
        ),
        SlideSpec(
            layout="two_column",
            title="已有进展与研究空白",
            left_title="已有进展",
            left_bullets=["模型：恒功率热行为预测", "亮点：兼顾温控策略优化"],
            right_title="研究空白",
            right_bullets=["基准：缺乏跨工况统一评测", "验证：缺少老化耦合实测"],
            right_emphasis=True,
        ),
        SlideSpec(
            layout="comparison_table",
            title="多文献横向对比矩阵",
            table_headers=["文献", "期刊", "OA", "被引", "核心主题"],
            table_rows=[
                ["Li (2022)", "Batteries", "OA", "6", "恒功率温控策略"],
                ["Makki (2023)", "Batteries", "OA", "14", "快充应力与隔膜退化"],
            ],
            column_widths=[1.2, 1.0, 0.6, 0.6, 2.2],
        ),
        SlideSpec(
            layout="roadmap",
            title="后续研究与实验路线",
            cards=[
                {"badge": "STEP 01", "heading": "滚雪球补漏", "body": "扩展引用链至 15 篇。", "highlight": "Week 1"},
                {"badge": "STEP 02", "heading": "指标对齐", "body": "统一热失控触发判据。", "highlight": "Week 2"},
                {"badge": "STEP 03", "heading": "Zotero 归档", "body": "批量导出 RIS/BibTeX。", "highlight": "Week 3"},
                {"badge": "STEP 04", "heading": "复现验证", "body": "补全实验对比图表。", "highlight": "Week 4"},
            ],
        ),
        SlideSpec(
            layout="references",
            title="参考文献",
            bullets=[
                "[1] LI J, XU S, DAI C, et al. Batteries, 2022, 8(11): 217. DOI:10.3390/batteries8110217."
            ],
        ),
        SlideSpec(
            layout="closing",
            title="致谢与交流",
            subtitle="感谢聆听 · 敬请批评指正",
        ),
    ]

    total = len(slides)
    for idx, slide in enumerate(slides, start=1):
        svg = render_template_slide_svg(slide, idx, total, tpl_dir, institution=inst)
        assert re.search(r"\{\{[A-Z0-9_]+\}\}", svg) is None
        # Verify restrained monochromatic palette: no old teal rainbow hues
        assert "#00677C" not in svg
        assert "#DDF3F2" not in svg
        assert "#660874" in svg
        root = ET.fromstring(svg)
        assert root.attrib["viewBox"] == "0 0 1280 720"


def test_prepare_meeting_dossier_in_memory_and_optional_save(tmp_path: Path) -> None:
    paper = Paper(
        doi="10.3390/batteries8110217",
        title="Characteristic Prediction for Lithium-Ion Batteries",
        authors=[Author(name="Junfu Li"), Author(name="Shaochun Xu")],
        year=2022,
        venue="Batteries",
        publisher="MDPI",
        volume="8",
        issue="11",
        pages="217",
        abstract="We study temperature control under constant power conditions.",
        citation_count=6,
        is_open_access=True,
    )
    bridge = PPTMasterBridge(Settings())

    mem_info = bridge.prepare_meeting_dossier(papers=[paper], topic="锂电池热安全组会")
    assert "source_md_path" not in mem_info
    assert "10.3390/batteries8110217" in mem_info["source_markdown"]

    out_dir = tmp_path / "meeting"
    disk_info = bridge.prepare_meeting_dossier(
        papers=[paper],
        topic="锂电池热安全组会",
        output_dir=out_dir,
    )
    assert Path(disk_info["source_md_path"]).is_file()


def test_build_pptx_with_real_logo_toc_closing_and_native_table(tmp_path: Path) -> None:
    settings = Settings()
    if settings.resolve_ppt_master_dir() is None:
        pytest.skip("engines/ppt-master not installed")

    # Create a tiny valid PNG emblem to verify real logo embedding
    logo_path = tmp_path / "school_logo.png"
    img = Image.new("RGBA", (120, 120), (0, 87, 141, 255))
    img.save(logo_path)

    inst = InstitutionProfile(
        university="示例大学",
        department="能源学院",
        motto="求真务实 · 追求卓越",
        logo_path=str(logo_path),
        primary_color="#1D4E89",
        presenter="张三",
        advisor="李四 教授",
        contact="zhangsan@example.edu.cn",
    )

    bridge = PPTMasterBridge(settings)
    out_dir = tmp_path / "clean_delivery"
    out_pptx = out_dir / "academic_report.pptx"

    slides = [
        SlideSpec(
            layout="cover",
            title="锂电池热安全文献汇报",
            subtitle="OpenScholar MCP × PPT Master",
            key_message="单主色极简学术风格 · 预留校徽校训",
            notes="封面备注。",
        ),
        SlideSpec(
            layout="toc",
            title="汇报目录",
            toc_items=[
                {"num": "01", "title": "横向对比", "subtitle": "多文献核心指标"},
                {"num": "02", "title": "总结致谢", "subtitle": "校徽校训封底"},
            ],
            notes="目录备注。",
        ),
        SlideSpec(
            layout="comparison_table",
            title="多文献横向对比矩阵",
            table_headers=["文献", "期刊", "OA", "被引", "核心主题"],
            table_rows=[
                ["Li (2022)", "Batteries", "OA", "6", "恒功率温控策略"],
                ["Makki (2023)", "Batteries", "OA", "14", "快充应力退化"],
            ],
            column_widths=[1.2, 1.0, 0.6, 0.6, 2.2],
            notes="原生表格备注。",
        ),
        SlideSpec(
            layout="closing",
            title="致谢与交流",
            subtitle="感谢聆听 · 敬请批评指正",
            notes="结尾备注。",
        ),
    ]

    result = bridge.build_pptx(
        slides=slides,
        output_path=out_pptx,
        template="grant_defense",
        include_notes=True,
        institution=inst,
    )

    assert out_pptx.is_file()
    assert [p.name for p in out_dir.iterdir()] == ["academic_report.pptx"]
    assert result["slide_count"] == 4
    assert result["native_table_count"] >= 1
    assert result["slides_with_notes"] == 4
    assert result["logo_embedded"] is True
    assert result["primary_color"] == "#1D4E89"

    prs = Presentation(str(out_pptx))
    assert len(prs.slide_masters) >= 1
    assert "封面备注" in prs.slides[0].notes_slide.notes_text_frame.text
    assert "结尾备注" in prs.slides[3].notes_slide.notes_text_frame.text


def test_build_pptx_frozen_in_process_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    settings = Settings()
    if settings.resolve_ppt_master_dir() is None:
        pytest.skip("engines/ppt-master not installed")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    bridge = PPTMasterBridge(settings)
    out_pptx = tmp_path / "frozen_report.pptx"
    slides = [
        SlideSpec(layout="cover", title="Frozen Test", subtitle="In-process runner"),
        SlideSpec(layout="closing", title="Thank You"),
    ]
    result = bridge.build_pptx(slides=slides, output_path=out_pptx, include_notes=False)
    assert out_pptx.is_file()
    assert result["slide_count"] == 2
