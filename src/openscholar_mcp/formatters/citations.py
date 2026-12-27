"""Verified citation formatters: BibTeX, RIS, GB/T 7714-2015, and APA 7th."""

from __future__ import annotations

import re

from openscholar_mcp.core.models import Paper

_NON_ALNUM_RE = re.compile(r"[^a-zA-Z0-9]+")
_LATEX_STOP_WORDS = {"a", "an", "the", "of", "on", "in", "for", "and", "to", "with"}


def _escape_bibtex(value: str) -> str:
    return (
        value.replace("\\", "\\textbackslash{}")
        .replace("&", "\\&")
        .replace("%", "\\%")
        .replace("_", "\\_")
        .replace("#", "\\#")
        .replace("$", "\\$")
    )


def _split_surname_given(full_name: str) -> tuple[str, str]:
    cleaned = full_name.strip()
    if not cleaned:
        return "Unknown", ""
    if "," in cleaned:
        parts = [p.strip() for p in cleaned.split(",", 1)]
        return parts[0], parts[1] if len(parts) > 1 else ""
    tokens = cleaned.split()
    if len(tokens) == 1:
        return tokens[0], ""
    return tokens[-1], " ".join(tokens[:-1])


def _make_bibtex_key(paper: Paper) -> str:
    if paper.authors:
        surname, _ = _split_surname_given(paper.authors[0].name)
        author_part = _NON_ALNUM_RE.sub("", surname).lower() or "anon"
    else:
        author_part = "anon"
    year_part = str(paper.year) if paper.year else "nd"
    words = [
        w.lower()
        for w in _NON_ALNUM_RE.split(paper.title)
        if w and w.lower() not in _LATEX_STOP_WORDS
    ]
    title_part = words[0] if words else "paper"
    return f"{author_part}{year_part}{title_part}"


def format_bibtex(paper: Paper) -> str:
    """Format a Paper as a BibTeX entry."""
    is_preprint = bool(
        (paper.venue or "").strip().lower() == "arxiv"
        or (paper.source_ids.get("arxiv") and not paper.doi)
    )
    entry_type = "misc" if is_preprint else "article"
    key = _make_bibtex_key(paper)
    fields: list[tuple[str, str]] = [("title", f"{{{_escape_bibtex(paper.title)}}}")]
    if paper.authors:
        authors_str = " and ".join(_escape_bibtex(a.name) for a in paper.authors)
        fields.append(("author", authors_str))
    if paper.year:
        fields.append(("year", str(paper.year)))
    if not is_preprint and paper.venue:
        fields.append(("journal", _escape_bibtex(paper.venue)))
    elif is_preprint and paper.source_ids.get("arxiv"):
        fields.append(("eprint", paper.source_ids["arxiv"]))
        fields.append(("archivePrefix", "arXiv"))
    if paper.volume:
        fields.append(("volume", paper.volume))
    if paper.issue:
        fields.append(("number", paper.issue))
    if paper.pages:
        fields.append(("pages", paper.pages.replace("-", "--")))
    if paper.publisher and not is_preprint:
        fields.append(("publisher", _escape_bibtex(paper.publisher)))
    if paper.doi:
        fields.append(("doi", paper.doi))
    if paper.url:
        fields.append(("url", paper.url))
    elif paper.doi:
        fields.append(("url", f"https://doi.org/{paper.doi}"))

    lines = [f"@{entry_type}{{{key},"]
    for name, val in fields:
        lines.append(f"  {name} = {{{val}}},")
    lines.append("}")
    return "\n".join(lines)


def format_ris(paper: Paper) -> str:
    """Format a Paper as a standard RIS record."""
    lines = ["TY  - JOUR", f"TI  - {paper.title}"]
    for author in paper.authors:
        surname, given = _split_surname_given(author.name)
        ris_name = f"{surname}, {given}" if given else surname
        lines.append(f"AU  - {ris_name}")
    if paper.year:
        lines.append(f"PY  - {paper.year}")
    if paper.venue:
        lines.append(f"JO  - {paper.venue}")
    if paper.publisher:
        lines.append(f"PB  - {paper.publisher}")
    if paper.volume:
        lines.append(f"VL  - {paper.volume}")
    if paper.issue:
        lines.append(f"IS  - {paper.issue}")
    if paper.pages:
        if "-" in paper.pages:
            sp, ep = paper.pages.split("-", 1)
            lines.append(f"SP  - {sp.strip()}")
            if ep.strip():
                lines.append(f"EP  - {ep.strip()}")
        else:
            lines.append(f"SP  - {paper.pages.strip()}")
    if paper.doi:
        lines.append(f"DO  - {paper.doi}")
    url = paper.url or (f"https://doi.org/{paper.doi}" if paper.doi else None)
    if url:
        lines.append(f"UR  - {url}")
    lines.append("ER  - ")
    return "\n".join(lines)


def _format_gbt_author(full_name: str) -> str:
    surname, given = _split_surname_given(full_name)
    if not given:
        return surname
    initials = " ".join(part[0].upper() for part in given.replace("-", " ").split() if part)
    return f"{surname.upper()} {initials}".strip()


def format_gbt7714(paper: Paper, index: int = 1) -> str:
    """Format a Paper according to GB/T 7714-2015."""
    if paper.authors:
        shown = [_format_gbt_author(a.name) for a in paper.authors[:3]]
        author_str = ", ".join(shown)
        if len(paper.authors) > 3:
            author_str += ", et al"
    else:
        author_str = "Anonymous"

    doc_type = "EB/OL" if (paper.venue or "").strip().lower() == "arxiv" else "J"
    parts = [f"[{index}] {author_str}. {paper.title.rstrip('.')}[{doc_type}]."]
    if paper.venue:
        venue_part = f"{paper.venue}"
        if paper.year:
            venue_part += f", {paper.year}"
        vol_issue = ""
        if paper.volume:
            vol_issue += f", {paper.volume}"
        if paper.issue:
            vol_issue += f"({paper.issue})"
        venue_part += vol_issue
        if paper.pages:
            venue_part += f": {paper.pages}"
        venue_part += "."
        parts.append(venue_part)
    elif paper.year:
        parts.append(f"{paper.year}.")

    if paper.doi:
        parts.append(f"DOI:{paper.doi}.")
    elif paper.url:
        parts.append(paper.url)
    return " ".join(parts)


def _format_apa_author(full_name: str) -> str:
    surname, given = _split_surname_given(full_name)
    if not given:
        return surname
    initials = " ".join(f"{part[0].upper()}." for part in given.replace("-", " ").split() if part)
    return f"{surname}, {initials}"


def format_apa(paper: Paper) -> str:
    """Format a Paper in APA 7th edition style."""
    if paper.authors:
        formatted = [_format_apa_author(a.name) for a in paper.authors]
        if len(formatted) == 1:
            author_str = formatted[0]
        elif len(formatted) <= 20:
            author_str = ", ".join(formatted[:-1]) + f", & {formatted[-1]}"
        else:
            author_str = ", ".join(formatted[:19]) + f", ... {formatted[-1]}"
    else:
        author_str = "Unknown Author"

    year_str = f"({paper.year})." if paper.year else "(n.d.)."
    parts = [f"{author_str} {year_str} {paper.title.rstrip('.')}."]
    if paper.venue:
        venue_str = f"*{paper.venue}*"
        if paper.volume:
            venue_str += f", *{paper.volume}*"
            if paper.issue:
                venue_str += f"({paper.issue})"
        if paper.pages:
            venue_str += f", {paper.pages}"
        venue_str += "."
        parts.append(venue_str)
    if paper.doi:
        parts.append(f"https://doi.org/{paper.doi}")
    elif paper.url:
        parts.append(paper.url)
    return " ".join(parts)


def export_papers(papers: list[Paper], fmt: str = "bibtex") -> str:
    """Export a list of papers into bibtex, ris, gbt7714, or apa text."""
    normalized = fmt.strip().lower().replace("-", "").replace("/", "")
    if normalized == "bibtex":
        return "\n\n".join(format_bibtex(p) for p in papers)
    if normalized == "ris":
        return "\n\n".join(format_ris(p) for p in papers)
    if normalized in ("gbt7714", "gbt", "gb7714"):
        return "\n".join(format_gbt7714(p, index=i) for i, p in enumerate(papers, start=1))
    if normalized == "apa":
        return "\n\n".join(format_apa(p) for p in papers)
    raise ValueError(
        f"Unsupported citation format '{fmt}'. Choose from: bibtex, ris, gbt7714, apa."
    )
