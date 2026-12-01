"""Corpus ingestion: turn whatever the case ships into one normalised corpus.

A case may contain any mix of
    corpus-manifest.json          paper metadata (DOI, authors, licence, hash)
    material.json                 an index of paragraphs across both papers
    primary-material.json         the first paper's content
    secondary-material.json       the second paper's content
    secondary-publisher.xml       the JATS source of the second paper
Nothing here assumes a fixed schema: records are discovered by shape, and every
guess is written into ``warnings`` so the run can say what it was unsure about.

Output (work/corpus.json):
    {"case_id", "papers": [...], "paragraphs": [...], "files": [...], "warnings": [...]}
A paragraph keeps the organiser's own id (JATS ``p/@id``) and a pid = "<source_id>#<jats_id>".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

try:                                        # the pinned image may not ship lxml
    from lxml import etree
    HAVE_LXML = True
except Exception:                           # pragma: no cover - exercised by the fallback test
    import xml.etree.ElementTree as etree
    HAVE_LXML = False

from .common import file_sha256, norm, read_json, write_json

ID_KEYS = ("paragraph_id", "paragraphid", "para_id", "paraid", "p_id", "pid", "id", "xml:id")
TEXT_KEYS = ("text", "content", "body", "paragraph", "plain_text", "value", "sentences", "passage")
PAPER_KEYS = ("source_id", "paper_id", "paperid", "doc_id", "document_id", "article_id", "doi")
SECTION_KEYS = ("section", "section_title", "sectiontitle", "heading", "sec", "chapter")
TITLE_KEYS = ("title", "article_title", "paper_title", "name")

MIN_PARA_CHARS = 40


def _first(d: dict, keys: tuple[str, ...]):
    for k in keys:
        if k in d and d[k] not in (None, "", [], {}):
            return d[k]
    return None


def _is_paragraph(obj: dict) -> bool:
    text = _first(obj, TEXT_KEYS)
    if isinstance(text, list):
        text = " ".join(str(x) for x in text)
    if not isinstance(text, str) or len(text.strip()) < MIN_PARA_CHARS:
        return False
    ident = _first(obj, ID_KEYS)
    return isinstance(ident, (str, int)) and str(ident).strip() != ""


def _walk(node, ctx: dict, out: list[dict], depth: int = 0) -> None:
    if depth > 12:
        return
    if isinstance(node, list):
        for item in node:
            _walk(item, ctx, out, depth + 1)
        return
    if not isinstance(node, dict):
        return
    for k in PAPER_KEYS:
        v = node.get(k)
        if isinstance(v, (str, int)) and str(v).strip():
            ctx = {**ctx, "paper": str(v).strip()}
            break
    for k in SECTION_KEYS:
        v = node.get(k)
        if isinstance(v, str) and v.strip():
            ctx = {**ctx, "section": v.strip()}
            break
    if _is_paragraph(node):
        text = _first(node, TEXT_KEYS)
        if isinstance(text, list):
            text = " ".join(str(x) for x in text)
        out.append({"jats_id": str(_first(node, ID_KEYS)).strip(),
                    "text": str(text), "paper_hint": ctx.get("paper"),
                    "section_hint": ctx.get("section"), "order": len(out)})
    else:
        # a plain mapping of id -> long text is a paragraph table in disguise
        long_strings = [(k, v) for k, v in node.items()
                        if isinstance(v, str) and len(norm(v)) >= 160]
        if len(long_strings) >= 2:
            for key, value in long_strings:
                out.append({"jats_id": str(key), "text": value,
                            "paper_hint": ctx.get("paper"),
                            "section_hint": ctx.get("section"), "order": len(out)})
            return
    for value in node.values():
        _walk(value, ctx, out, depth + 1)


def _jats_localname(el) -> str:
    tag = el.tag
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def _parse_root(path: Path):
    if HAVE_LXML:
        parser = etree.XMLParser(recover=True, resolve_entities=False, huge_tree=True)
        return etree.parse(str(path), parser).getroot()
    return etree.parse(str(path)).getroot()


def _parents(root) -> dict:
    return {child: parent for parent in root.iter() for child in parent}


def parse_jats(path: Path) -> dict:
    """JATS article -> {meta, paragraphs[{jats_id, section, text}]}.

    Works with lxml when it is installed and with the standard library otherwise; the
    evaluation image is not guaranteed to ship lxml, and an import error there would take
    the whole skill down.
    """
    root = _parse_root(path)
    parents = _parents(root)

    meta: dict = {"title": None, "doi": None, "authors": [], "license": None, "year": None}
    for el in root.iter():
        name = _jats_localname(el)
        text = norm("".join(el.itertext()))
        if name == "article-title" and meta["title"] is None and text:
            meta["title"] = text
        elif name == "article-id" and (el.get("pub-id-type") or "").lower() == "doi":
            meta["doi"] = meta["doi"] or (text or el.text or "").strip()
        elif name == "license" and meta["license"] is None:
            href = el.get("{http://www.w3.org/1999/xlink}href")
            meta["license"] = href or (text[:120] if text else None)
        elif name == "year" and meta["year"] is None and text.isdigit():
            meta["year"] = int(text)
        elif name == "contrib":
            surname = given = None
            for child in el.iter():
                cn = _jats_localname(child)
                if cn == "surname":
                    surname = norm("".join(child.itertext()))
                elif cn == "given-names":
                    given = norm("".join(child.itertext()))
            if surname:
                meta["authors"].append(f"{given or ''} {surname}".strip())

    paragraphs: list[dict] = []
    for body_name in ("body", "abstract", "back"):
        for body in root.iter():
            if _jats_localname(body) != body_name:
                continue
            for el in body.iter():
                if _jats_localname(el) != "p":
                    continue
                text = norm("".join(el.itertext()))
                if len(text) < MIN_PARA_CHARS:
                    continue
                section = None
                parent = parents.get(el)
                while parent is not None:
                    if _jats_localname(parent) == "sec":
                        for child in parent:
                            if _jats_localname(child) == "title":
                                section = norm("".join(child.itertext())) or section
                                break
                        break
                    parent = parents.get(parent)
                paragraphs.append({
                    "jats_id": (el.get("id") or f"auto-{len(paragraphs) + 1}").strip(),
                    "section": section or body_name,
                    "text": text,
                })
            if paragraphs:
                break
    return {"meta": meta, "paragraphs": paragraphs}


def _manifest_papers(path: Path) -> list[dict]:
    data = read_json(path)
    found: list[dict] = []

    def walk(node, depth=0):
        if depth > 6:
            return
        if isinstance(node, dict):
            has_paper_marks = any(k in node for k in ("doi", "title", "authors", "license", "licence"))
            if has_paper_marks and not _is_paragraph(node):
                found.append(node)
            for v in node.values():
                walk(v, depth + 1)
        elif isinstance(node, list):
            for item in node:
                walk(item, depth + 1)

    walk(data)
    papers = []
    for raw in found:
        title = _first(raw, ("title", "article_title", "name"))
        doi = _first(raw, ("doi", "DOI"))
        authors = _first(raw, ("authors", "author"))
        if isinstance(authors, list):
            authors = [norm(a if isinstance(a, str) else (a.get("name") or a.get("surname") or "")) for a in authors]
        elif isinstance(authors, str):
            authors = [norm(authors)]
        else:
            authors = []
        if not (title or doi):
            continue
        papers.append({
            "organizer_id": str(_first(raw, ("source_id", "paper_id", "doc_id", "article_id")) or doi or "").strip() or None,
            "doi": str(doi).strip() if doi else None,
            "title": norm(title) if title else None,
            "authors": [a for a in authors if a],
            "year": _first(raw, ("year", "publication_year")),
            "license": _first(raw, ("license", "licence", "rights")),
            "sha256": _first(raw, ("sha256", "hash", "checksum", "source_hash")),
        })
    return papers


def _pdf_paragraphs(path: Path) -> list[dict]:
    """Last-resort PDF text, only when no structured material produced paragraphs.

    The revised case contract ships text/JATS, not PDFs, so this path should not fire;
    it exists so that a PDF-only variant degrades to "read the text" instead of "unable".
    """
    try:
        import fitz  # pymupdf
        doc = fitz.open(str(path))
        return [{"jats_id": f"page-{i + 1}", "section": f"page {i + 1}",
                 "text": norm(page.get_text())} for i, page in enumerate(doc)
                if len(norm(page.get_text())) >= MIN_PARA_CHARS]
    except Exception:
        pass
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        out = []
        for i, page in enumerate(reader.pages):
            text = norm(page.extract_text() or "")
            if len(text) >= MIN_PARA_CHARS:
                out.append({"jats_id": f"page-{i + 1}", "section": f"page {i + 1}", "text": text})
        return out
    except Exception:
        return []


def _salvage_strings(data, stem: str, min_chars: int = 160) -> list[dict]:
    """Last-resort paragraph recovery from an unknown JSON shape.

    Anything that is a long string becomes a paragraph with a generated id. The offsets
    stay exact because the text is the string itself; what is lost is the organiser's id,
    which the warning says out loud.
    """
    found: list[tuple[str, str]] = []

    def walk(node, path: str, depth: int = 0):
        if depth > 8:
            return
        if isinstance(node, str):
            text = norm(node)
            if len(text) >= min_chars:
                found.append((path.strip("/") or f"auto-{len(found) + 1}", text))
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}/{k}", depth + 1)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}/{i}", depth + 1)

    walk(data, "")
    if not found:
        return []
    out = []
    for i, (path, text) in enumerate(found):
        if "<p " in text or "<p>" in text:
            embedded = _embedded_jats(text)
            if embedded:
                for j, rec in enumerate(embedded):
                    out.append({"jats_id": rec["jats_id"], "text": rec["text"],
                                "section_hint": rec.get("section"), "order": len(out)})
                continue
        out.append({"jats_id": f"{stem}-{i + 1}", "text": text,
                    "section_hint": path.rsplit("/", 1)[0] or None, "order": len(out)})
    return out


def _embedded_jats(fragment: str) -> list[dict]:
    """Paragraphs from JATS/HTML markup that arrived as a JSON string."""
    root = None
    try:
        wrapped = f"<root>{fragment}</root>".encode("utf-8")
        if HAVE_LXML:
            root = etree.fromstring(wrapped, etree.XMLParser(recover=True, resolve_entities=False))
        else:
            root = etree.fromstring(wrapped)
    except Exception:
        root = None
    out = []
    if root is not None:
        for el in root.iter():
            if _jats_localname(el) != "p":
                continue
            text = norm("".join(el.itertext()))
            if len(text) < MIN_PARA_CHARS:
                continue
            out.append({"jats_id": (el.get("id") or f"p-{len(out) + 1}").strip(),
                        "text": text, "section": None})
        if out:
            return out
    # last resort: pull <p ...>...</p> blocks out of the string with a regex
    for match in re.finditer(r"<p\\b([^>]*)>(.*?)</p>", fragment, re.I | re.S):
        attrs, body = match.group(1), match.group(2)
        ident = re.search(r'id="([^"]+)"', attrs)
        text = norm(re.sub(r"<[^>]+>", " ", body))
        if len(text) < MIN_PARA_CHARS:
            continue
        out.append({"jats_id": (ident.group(1) if ident else f"p-{len(out) + 1}").strip(),
                    "text": text, "section": None})
    return out


def ingest(input_dir: Path, out: Path, case_id: str | None = None) -> dict:
    input_dir = Path(input_dir)
    files = sorted(p for p in input_dir.rglob("*") if p.is_file())
    warnings: list[str] = []
    corpus: dict = {"case_id": case_id, "papers": [], "paragraphs": [],
                    "files": [], "warnings": warnings, "inputs": {}}

    manifest = None
    for p in files:
        low = p.name.lower()
        role = "primary" if "primary" in low else ("secondary" if "second" in low else None)
        if low.endswith(".json") and "manifest" in low:
            manifest = p
        corpus["files"].append({"path": str(p.relative_to(input_dir)), "sha256": file_sha256(p),
                                "kind": "jats" if low.endswith(".xml") else p.suffix.lstrip("."),
                                "role": role})

    if manifest:
        try:
            papers = _manifest_papers(manifest)
        except Exception as exc:  # malformed manifest must not stop the run
            warnings.append(f"corpus-manifest unreadable ({type(exc).__name__}); falling back to file roles")
            papers = []
        corpus["papers"] = papers
        corpus["inputs"]["manifest"] = str(manifest.name)

    loose: list[Path] = []
    for p in files:
        low = p.name.lower()
        if p == manifest or low in ("case.json", "task.md", "claims.json") or \
                (low.startswith("readme") and p.suffix.lower() in (".md", ".txt")):
            continue
        role = "primary" if "primary" in low else ("secondary" if "second" in low else None)
        records: list[dict] = []
        meta: dict = {}
        if low.endswith(".xml"):
            try:
                parsed = parse_jats(p)
                records = parsed["paragraphs"]
                meta = parsed["meta"]
                corpus["inputs"].setdefault("jats", []).append(p.name)
            except Exception as exc:
                warnings.append(f"{p.name}: JATS parse failed ({type(exc).__name__}: {exc})")
                continue
        elif low.endswith(".json"):
            try:
                data = read_json(p)
            except Exception as exc:
                warnings.append(f"{p.name}: JSON parse failed ({type(exc).__name__})")
                continue
            raw: list[dict] = []
            _walk(data, {}, raw)
            records = raw
            corpus["inputs"].setdefault("json", []).append(p.name)
            if not raw:
                records = _salvage_strings(data, p.stem)
                if records:
                    warnings.append(f"{p.name}: no paragraph-shaped objects; salvaged {len(records)} "
                                    f"long string(s) as paragraphs with generated ids — quote positions "
                                    f"are still exact, but the ids are not the organiser's")
                else:
                    warnings.append(f"{p.name}: no paragraph-shaped records found")
        elif low.endswith((".txt", ".md")):
            # a markdown/text file is only read when nothing structured was supplied —
            # otherwise a README next to the corpus would become a "paragraph"
            loose.append(p)
            continue
        else:
            continue

        paper_key = role or (p.stem if not corpus["papers"] else None)
        for rec in records:
            hint = rec.get("paper_hint") or paper_key
            corpus["paragraphs"].append({
                "jats_id": rec["jats_id"],
                "text": norm(rec["text"]),
                "source_hint": norm(str(hint)) if hint else None,
                "section_hint": rec.get("section_hint"),
                "file": p.name,
                "role": role,
                "meta": meta,
            })

    if not corpus["paragraphs"] and loose:
        warnings.append("no structured paragraph records found: falling back to plain-text files")
        for p in loose:
            text = norm(p.read_text(encoding="utf-8", errors="replace"))
            corpus["paragraphs"].append({
                "jats_id": p.stem, "text": text, "source_hint": None,
                "section_hint": p.stem, "file": p.name, "role": None, "meta": {},
            })

    if not corpus["paragraphs"]:
        pdfs = [p for p in files if p.suffix.lower() == ".pdf"]
        for p in pdfs:
            text_paras = _pdf_paragraphs(p)
            for rec in text_paras:
                corpus["paragraphs"].append({
                    "jats_id": rec["jats_id"], "text": rec["text"], "source_hint": None,
                    "section_hint": rec.get("section"), "file": p.name, "role": None, "meta": {},
                })
            if text_paras:
                warnings.append(f"{p.name}: no structured material found; paragraphs come from PDF "
                                f"page text, so ids are page-based and are NOT the organiser's "
                                f"paragraph ids")
        if pdfs and not corpus["paragraphs"]:
            warnings.append("PDFs were supplied but no text layer could be read (scanned PDF?)")

    # --- assign papers ------------------------------------------------------
    if not corpus["papers"]:
        # no manifest: one paper per detected role, plus one for material that carried no role
        metas: dict[str, dict] = {}
        for para in corpus["paragraphs"]:
            role = para.get("role")
            if role and role not in metas and para.get("meta"):
                metas[role] = para["meta"]
        groups: list[tuple[str, dict]] = []
        for role in ("primary", "secondary"):
            if any(p.get("role") == role for p in corpus["paragraphs"]):
                groups.append((role, metas.get(role, {})))
        if any(p.get("role") is None for p in corpus["paragraphs"]) or not groups:
            groups.append(("aux", {}))
        papers = []
        for role, meta in groups:
            papers.append({"organizer_id": meta.get("doi"), "doi": meta.get("doi"),
                           "title": meta.get("title"), "authors": meta.get("authors") or [],
                           "year": meta.get("year"), "license": meta.get("license"),
                           "sha256": None, "role": role})
            for para in corpus["paragraphs"]:
                if (para.get("role") or "aux") == role:
                    para["role"] = role
        corpus["papers"] = papers
        warnings.append(f"no corpus-manifest: {len(papers)} paper(s) reconstructed from file names and "
                        f"JATS metadata only")
    for i, paper in enumerate(corpus["papers"]):
        paper.setdefault("organizer_id", paper.get("doi"))
        paper["source_id"] = f"P{i + 1}"
        paper.setdefault("role", "primary" if i == 0 else ("secondary" if i == 1 else f"paper{i + 1}"))
        paper.setdefault("order", i)
        paper["short"] = f"P{i + 1}"

    by_short = {p["short"]: p["source_id"] for p in corpus["papers"]}
    role_to_short = {p["role"]: p["short"] for p in corpus["papers"]}

    # paragraph source resolution: role > hint > first paper
    out_paras, seen = [], set()
    for para in corpus["paragraphs"]:
        short = role_to_short.get(para["role"] or "aux") or None
        hint = para.get("source_hint")
        if hint:
            if hint in by_short:
                short = hint
            else:
                for p in corpus["papers"]:
                    ids = {str(p.get("doi")), str(p.get("organizer_id")), p["source_id"], p["short"]}
                    if hint in ids:
                        short = p["short"]
                        break
        short = short or corpus["papers"][0]["short"]
        src = by_short[short]
        pid = f"{src}#{para['jats_id']}"
        if pid in seen:
            continue
        seen.add(pid)
        out_paras.append({
            "pid": pid, "source_id": src, "source_short": short,
            "jats_id": para["jats_id"], "section": para.get("section_hint"),
            "text": para["text"], "chars": len(para["text"]), "file": para["file"],
        })
    out_paras.sort(key=lambda r: (r["source_short"], r["pid"]))
    for i, para in enumerate(out_paras):
        para["order"] = i
    corpus["paragraphs"] = out_paras

    for paper in corpus["papers"]:
        paper["paragraphs"] = sum(1 for p in out_paras if p["source_id"] == paper["source_id"])
        paper["chars"] = sum(p["chars"] for p in out_paras if p["source_id"] == paper["source_id"])

    if len(corpus["papers"]) < 2:
        warnings.append("fewer than two papers detected: cross-paper alignment is not possible on this input")
    if not out_paras:
        warnings.append("no paragraphs extracted: check that material files are JSON/XML with paragraph ids and text")

    write_json(out, corpus)
    return corpus
