"""Unit tests for BibTeX, RIS, GB/T 7714, and APA citation formatters."""

import pytest

from openscholar_mcp.core.models import Author, Paper
from openscholar_mcp.formatters.citations import (
    export_papers,
    format_apa,
    format_bibtex,
    format_gbt7714,
    format_ris,
)


def _sample_paper() -> Paper:
    return Paper(
        doi="10.3390/en17020300",
        title="Thermal Safety & Modeling of Solid_State Batteries",
        authors=[
            Author(name="Alice Smith"),
            Author(name="Bob Jones"),
            Author(name="Carol Lee"),
            Author(name="David Wang"),
        ],
        year=2024,
        venue="Energies",
        publisher="MDPI",
        volume="17",
        issue="2",
        pages="300-318",
        url="https://www.mdpi.com/1996-1073/17/2/300",
    )


def test_format_bibtex_article() -> None:
    bib = format_bibtex(_sample_paper())
    assert bib.startswith("@article{smith2024thermal,")
    assert "title = {{Thermal Safety \\& Modeling of Solid\\_State Batteries}}," in bib
    assert "author = {Alice Smith and Bob Jones and Carol Lee and David Wang}," in bib
    assert "journal = {Energies}," in bib
    assert "pages = {300--318}," in bib
    assert "doi = {10.3390/en17020300}," in bib
    assert "{{{" not in bib


def test_format_bibtex_arxiv_preprint() -> None:
    paper = Paper(
        title="Attention Is All You Need",
        authors=[Author(name="Ashish Vaswani")],
        year=2017,
        venue="arXiv",
        source_ids={"arxiv": "1706.03762"},
        url="https://arxiv.org/abs/1706.03762",
    )
    bib = format_bibtex(paper)
    assert bib.startswith("@misc{vaswani2017attention,")
    assert "eprint = {1706.03762}," in bib
    assert "archivePrefix = {arXiv}," in bib


def test_format_ris() -> None:
    ris = format_ris(_sample_paper())
    assert "TY  - JOUR" in ris
    assert "AU  - Smith, Alice" in ris
    assert "PY  - 2024" in ris
    assert "JO  - Energies" in ris
    assert "SP  - 300" in ris
    assert "EP  - 318" in ris
    assert "DO  - 10.3390/en17020300" in ris
    assert ris.endswith("ER  - ")


def test_format_gbt7714() -> None:
    gbt = format_gbt7714(_sample_paper(), index=2)
    assert gbt.startswith("[2] SMITH A, JONES B, LEE C, et al.")
    assert "[J]. Energies, 2024, 17(2): 300-318. DOI:10.3390/en17020300." in gbt


def test_format_apa_minimal_paper() -> None:
    minimal = Paper(title="Sparse Record Study")
    apa = format_apa(minimal)
    assert apa == "Unknown Author (n.d.). Sparse Record Study."


def test_export_papers_invalid_format() -> None:
    with pytest.raises(ValueError, match="Unsupported citation format"):
        export_papers([_sample_paper()], fmt="chicago")
