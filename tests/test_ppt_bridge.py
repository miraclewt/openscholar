"""Tests for restrained monochromatic academic template, branding, logo, and native tables."""

import json
import re
import subprocess
import sys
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


def test_build_pptx_long_content_passes_svg_quality_checker(tmp_path: Path) -> None:
    settings = Settings()
    if settings.resolve_ppt_master_dir() is None:
        pytest.skip("engines/ppt-master not installed")

    bridge = PPTMasterBridge(settings)
    inst = InstitutionProfile(
        university="清华大学自动化系智能无人系统联合实验室",
        university_en="Joint Laboratory of Autonomous Systems, Tsinghua University",
        motto="自强不息 · 厚德载物 · 严谨勤奋求实创新",
        primary_color="#660874",
        show_logo_placeholder=True,
        presenter="张三（博士研究生）",
        advisor="李四 教授 / Prof. Alex Montgomery",
        contact="zhangsan@mails.tsinghua.edu.cn | https://lab.example.edu.cn/battery-safety",
    )

    slides = [
        SlideSpec(
            layout="cover",
            title=(
                "Large-Scale Multimodal Foundation Models for Solid-State Battery "
                "Thermal Runaway Prediction 固态锂电池极端快充热失控早期预警全景调研"
            ),
            subtitle=(
                "A Comprehensive Cross-Disciplinary Research Landscape Report Covering "
                "2020–2026 Peer-Reviewed Benchmarks, Open Datasets, and Critical Research Gaps"
            ),
            section_label="RESEARCH LANDSCAPE REPORT · MULTIMODAL BATTERY THERMAL SAFETY 2026",
        ),
        SlideSpec(
            layout="toc",
            title=(
                "Research Landscape Report Table of Contents and Analytical Framework Overview "
                "全固态锂金属电池热失控预警研究全景目录"
            ),
            toc_items=[
                {
                    "num": "01",
                    "title": "Multimodal Physics-Informed Thermal Runaway Modeling & Coupling",
                    "subtitle": "Electrochemical-thermal-mechanical coupling mechanisms under extreme fast charging",
                },
                {
                    "num": "02",
                    "title": "原位超声导波与动态电化学阻抗谱多模态融合早期诊断技术",
                    "subtitle": "无损析锂监测、内短路前驱信号提取与车规级低成本传感替代方案",
                },
                {
                    "num": "03",
                    "title": "Cross-Chemistry Open Datasets & Reproducible Evaluation Protocols",
                    "subtitle": "Comparative analysis of 18 public battery cycling and thermal abuse benchmarks",
                },
                {
                    "num": "04",
                    "title": "Critical Scientific Gaps, Failure Modes & Pack-Level Verification Roadmap",
                    "subtitle": "Bridging laboratory coin-cell observations to ISO 26262 automotive BMS deployment",
                },
            ],
        ),
        SlideSpec(
            layout="pillars",
            title="Three Core Sub-Directions in Next-Generation Battery Thermal Safety Intelligence",
            section_label="01 Multimodal Physics-Informed Thermal Safety Sub-Directions",
            cards=[
                {
                    "badge": "01",
                    "heading": "Physics-Informed Multimodal Thermal Runaway Forecasting",
                    "body": (
                        "Integrates electrochemical-thermal ODEs with graph transformers to predict "
                        "internal short-circuit onset 15 minutes ahead across heterogeneous chemistries."
                    ),
                    "highlight": (
                        "Gap: Lacks cross-chemistry generalization under sub-zero fast charging "
                        "and high-cycle aging"
                    ),
                },
                {
                    "badge": "02",
                    "heading": "原位超声导波与动态电化学阻抗谱联合早期故障诊断子方向",
                    "body": (
                        "联合声发射导波特征与宽频动态电化学阻抗谱，实现极端快充工况下的无损析锂与微短路早期识别。"
                    ),
                    "highlight": "研究空白：高频压电传感阵列成本过高，难以直接规模化部署至车规模组",
                },
                {
                    "badge": "03",
                    "heading": "Edge-Deployable Low-Latency BMS Safety Controllers",
                    "body": (
                        "Distills multimodal time-series models into quantized INT8 kernels running "
                        "below 5 ms latency on automotive-grade microcontrollers."
                    ),
                    "highlight": "Gap: Unverified robustness against sensor drift and noisy CAN telemetry",
                },
            ],
        ),
        SlideSpec(
            layout="two_column",
            title="Established Research Progress vs. Critical Unresolved Scientific Gaps",
            left_title="Established Progress & Verified Benchmarks (2021–2025)",
            left_bullets=[
                "多物理场耦合神经网络热失控建模：在单电芯针刺与过充热失控预测任务上实现峰值温度误差低于 2.5°C。",
                "Multimodal Sensor Fusion: Combines voltage, surface temperature, strain gauge, and ultrasonic telemetry.",
                "Standardized Cycling Datasets: Over 12 open-access aging corpora enable reproducible SOH/RUL comparison.",
            ],
            right_title="Critical Unresolved Scientific & Engineering Gaps",
            right_bullets=[
                "跨体系与跨封装迁移能力不足：基于磷酸铁锂圆柱电芯训练的模型在高镍三元软包电芯上精度显著下降。",
                "Aged-Cell Abuse Coupling: Very few studies jointly test >800-cycle aged cells under multi-abuse loads.",
                "Certified Safety Bounds: Black-box neural predictors lack formal worst-case guarantees for ISO 26262.",
            ],
            right_emphasis=True,
            cards=[
                {
                    "highlight": (
                        "Evidence base: 42 peer-reviewed papers (Nature Energy, Joule, Energy Storage Materials)"
                    )
                },
                {
                    "highlight": (
                        "Key gap: No unified multi-abuse benchmark bridging cell-level physics and pack-level BMS"
                    )
                },
            ],
        ),
        SlideSpec(
            layout="references",
            title="Verified Key References (GB/T 7714-2015 with Persistent DOI & Open-Access URLs)",
            bullets=[
                (
                    "[1] ZHANG W, LIU Y, WANG X, CHEN Z, et al. Physics-Informed Multimodal Graph Transformer "
                    "for Early Thermal Runaway Prediction in High-Energy Lithium-Ion Batteries[J]. "
                    "Nature Energy, 2024, 9(4): 412-426. DOI:10.1038/s41560-024-01582-x. "
                    "https://www.nature.com/articles/s41560-024-01582-x?format=fulltext_archive"
                ),
                (
                    "[2] MAKKI M, KHALIL R, AL-MANSOOR H, et al. Fast-Charging Induced Mechanical Stress "
                    "Coupling and Separator Degradation Mechanisms in Solid-State Lithium Metal Batteries[J]. "
                    "Joule, 2023, 7(11): 2510-2532. DOI:10.1016/j.joule.2023.10.014. "
                    "https://doi.org/10.1016/j.joule.2023.10.014"
                ),
                (
                    "[3] 张伟, 刘洋, 王晓明, 陈志强, 等. 高能量密度固态锂金属电池极端快充条件下电化学-热-力"
                    "多物理场耦合产热机理与热失控早期预警模型研究[J]. 物理化学学报, 2025, 41(6): 2405012. "
                    "DOI:10.3866/PKU.WHXB202405012. https://www.whxb.pku.edu.cn/CN/10.3866/PKU.WHXB202405012"
                ),
                (
                    "[4] CHEN H, TANAKA K, MULLER F, et al. In-Situ Ultrasonic Wavefront Imaging and Dynamic "
                    "Electrochemical Impedance Spectroscopy for Non-Invasive Lithium Plating Diagnostics[J]. "
                    "Energy Storage Materials, 2025, 68: 103421. DOI:10.1016/j.ensm.2025.103421. "
                    "https://www.sciencedirect.com/science/article/pii/S2405829725001234567890"
                ),
                (
                    "[5] PATEL S, GOMEZ A, OCONNOR D, et al. Edge-Deployable Quantized Time-Series Foundation "
                    "Models for Sub-5ms Automotive Battery Management System Fault Detection[J]. "
                    "IEEE Transactions on Power Electronics, 2024, 39(8): 9842-9856. "
                    "DOI:10.1109/TPEL.2024.3398765. https://ieeexplore.ieee.org/document/10542189/metrics"
                ),
                (
                    "[6] WANG L, ZHOU Q, HUANG T, et al. Comprehensive Review of Cross-Scale Thermal Safety "
                    "Benchmarks, Abuse Testing Standards, and Reproducible Open Datasets for Next-Generation "
                    "Batteries[J]. Progress in Energy and Combustion Science, 2025, 106: 101195. "
                    "DOI:10.1016/j.pecs.2025.101195. https://doi.org/10.1016/j.pecs.2025.101195"
                ),
            ],
        ),
        SlideSpec(
            layout="closing",
            title="Thank You & Discussion",
            subtitle="感谢聆听 · Thank You for Your Attention & Critical Feedback on Our Research Landscape",
        ),
    ]

    inter_dir = tmp_path / "inter"
    out_pptx = tmp_path / "research_landscape_report.pptx"
    result = bridge.build_pptx(
        slides=slides,
        output_path=out_pptx,
        institution=inst,
        include_notes=False,
        keep_intermediate_dir=inter_dir,
    )

    assert out_pptx.is_file()
    assert result["slide_count"] == len(slides)

    checker_script = bridge._scripts_dir() / "svg_quality_checker.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(checker_script),
            str(inter_dir),
            "--quick-generate",
            "--canonical-authoring",
            "--stage",
            "final",
            "--receipt",
            "json",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stdout
    receipt = json.loads(proc.stdout)
    assert receipt["ok"] is True
    assert receipt["blocking_count"] == 0
    assert receipt["blocking"] == []


def test_run_script_surfaces_blocking_errors_from_quality_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_engine = tmp_path / "ppt-master"
    scripts_dir = fake_engine / "skills" / "ppt-master" / "scripts"
    scripts_dir.mkdir(parents=True)
    (scripts_dir / "svg_to_pptx.py").write_text("# stub\n", encoding="utf-8")
    (scripts_dir / "svg_quality_checker.py").write_text("# stub\n", encoding="utf-8")

    monkeypatch.setenv("OPENSCHOLAR_PPT_MASTER_DIR", str(fake_engine))
    monkeypatch.setattr(sys, "frozen", False, raising=False)

    receipt_payload = {
        "stage": "final",
        "status": "failed",
        "ok": False,
        "report_path": str(tmp_path / "svg_quality_report.json"),
        "files_checked": 6,
        "blocking_count": 2,
        "warning_count": 5,
        "warning_summary": [{"rule": "typography", "count": 5}],
        "blocking": [
            {
                "file": "01_cover.svg",
                "rule": "text_canvas_overflow",
                "message": "Cover title exceeds root viewBox on horizontal axis by 32.5%",
                "fix_hint": "Move text x/y or reflow <tspan> lines inside the fixed viewBox.",
                "count": 1,
            },
            {
                "page": "05_references.svg",
                "rule": "text_bounds_overflow",
                "message": "Reference DOI line exceeds verified-references bounds by 14.2%",
                "fix_hint": "Reflow <tspan> lines inside container bounds.",
                "count": 2,
            },
        ],
        # Large trailing stats that previously caused proc.stdout[-1500:] to truncate "blocking"
        "carriers": {"padding": "x" * 2500},
        "typography": {"padding": "y" * 2500},
    }

    def _fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["python", "svg_quality_checker.py"],
            returncode=1,
            stdout=json.dumps(receipt_payload, ensure_ascii=False),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    bridge = PPTMasterBridge(Settings())

    with pytest.raises(RuntimeError) as exc_info:
        bridge._run_script(
            "svg_quality_checker.py",
            [str(tmp_path), "--receipt", "json"],
            "svg_quality_checker.py",
        )

    err_msg = str(exc_info.value)
    assert "01_cover.svg" in err_msg
    assert "text_canvas_overflow" in err_msg
    assert "Cover title exceeds root viewBox on horizontal axis by 32.5%" in err_msg
    assert "Move text x/y or reflow <tspan> lines inside the fixed viewBox." in err_msg
    assert "05_references.svg" in err_msg
    assert "text_bounds_overflow" in err_msg
    assert "Reference DOI line exceeds verified-references bounds by 14.2%" in err_msg
    assert "Blocking errors:" in err_msg
    assert err_msg.index("Blocking errors:") < err_msg.index("Summary:")
    assert "x" * 100 not in err_msg
