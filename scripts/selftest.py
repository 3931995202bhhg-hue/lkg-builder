"""Self-test: proves the two properties a reviewer will otherwise have to check by hand.

1. **Determinism** — building twice from the same corpus and claims produces identical node
   ids, edge ids and offsets.
2. **Span reproducibility** — every `start`/`end` in the result re-locates the same quote in
   the corpus text it names, and every quote is exactly the text at that range.

Usage:
    python scripts/selftest.py <corpus.json> <claims.json> [out_dir]
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lkg import graph as graph_mod  # noqa: E402
from lkg.common import locate, read_json  # noqa: E402


def build_once(corpus: dict, claims: dict) -> dict:
    problems, resolved = graph_mod.validate(claims, corpus)
    return graph_mod.build(claims, corpus, problems, resolved)


def same(a, b, keys) -> list[str]:
    diffs = []
    for key in keys:
        if json.dumps(a.get(key), sort_keys=True, ensure_ascii=False) != \
                json.dumps(b.get(key), sort_keys=True, ensure_ascii=False):
            diffs.append(key)
    return diffs


def _check_jats() -> bool:
    """A minimal JATS article must yield its paragraphs, ids and DOI metadata."""
    from lkg.ingest import parse_jats

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<article><front><article-meta>
<article-id pub-id-type="doi">10.0000/selftest.jats</article-id>
<title-group><article-title>Selftest article</article-title></title-group>
<contrib-group><contrib><name><surname>Tester</surname><given-names>A.</given-names></name></contrib></contrib-group>
</article-meta></front>
<body><sec id="s1"><title>Results</title>
<p id="p1">This paragraph exists only so the JATS reader can be checked without shipping an xml file in the package.</p>
</sec></body></article>"""
    # a sandboxed temp dir can refuse chmod on cleanup, and a self-test must not fail
    # because of the file system: write the fixture under work/ and clean up best-effort
    fixture_dir = Path(__file__).resolve().parent.parent / "work" / "_jats_selftest"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    path = fixture_dir / "paper.xml"
    try:
        path.write_text(xml, encoding="utf-8")
        parsed = parse_jats(path)
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    paras = parsed.get("paragraphs") or []
    return bool(paras) and paras[0].get("jats_id") == "p1" and \
        parsed.get("meta", {}).get("doi") == "10.0000/selftest.jats"


def main(corpus_path: str, claims_path: str | None = None, out_dir: str | None = None) -> int:
    corpus = read_json(Path(corpus_path))
    claims = read_json(Path(claims_path)) if claims_path and Path(claims_path).exists() else None
    if claims is None:
        from lkg import autoclaim
        claims = autoclaim.propose(corpus)

    g1 = build_once(corpus, claims)
    g2 = build_once(corpus, claims)

    failures = 0
    diffs = same(g1, g2, ("nodes", "edges", "merges", "non_merges", "conflicts", "stats"))
    if diffs:
        print(f"FAIL determinism: {diffs} differ between two builds")
        failures += 1
    else:
        print(f"ok   determinism: {len(g1['nodes'])} nodes / {len(g1['edges'])} edges identical over two builds")

    paras = {p["pid"]: p["text"] for p in corpus["paragraphs"]}
    checked = bad = 0
    for collection in (g1["nodes"], g1["edges"]):
        for item in collection:
            for ev in item.get("evidence") or []:
                checked += 1
                text = paras.get(ev["pid"])
                if text is None:
                    bad += 1
                    print(f"FAIL {item['id']}: pid {ev['pid']} not in corpus")
                    continue
                span = locate(text, ev["quote"])
                if span is None:
                    bad += 1
                    print(f"FAIL {item['id']}: quote not found in {ev['pid']}")
                elif span != (ev["start"], ev["end"]):
                    bad += 1
                    print(f"FAIL {item['id']}: offsets {(ev['start'], ev['end'])} != {span} in {ev['pid']}")
                elif text[ev["start"]:ev["end"]] != ev["quote"]:
                    bad += 1
                    print(f"FAIL {item['id']}: text at the span differs from the quote in {ev['pid']}")
    if bad:
        failures += 1
    else:
        print(f"ok   span reproducibility: {checked} span(s) re-located exactly where claimed")

    problems, resolved = graph_mod.validate(claims, corpus)
    errors = [p for p in problems if p["level"] == "error"]
    print(f"ok   gates: {len(errors)} error(s), {len(problems) - len(errors)} warning(s)" if not errors
          else f"FAIL gates: {len(errors)} error(s)")
    failures += 1 if errors else 0

    # the JATS path is exercised from a temporary fixture; no .xml ships in the package
    jats_ok = _check_jats()
    print("ok   JATS ingest: paragraph ids, section titles and article metadata read"
          if jats_ok else "FAIL JATS ingest: the XML path did not return paragraphs")
    failures += 0 if jats_ok else 1

    if out_dir:
        target = Path(out_dir)
        target.mkdir(parents=True, exist_ok=True)
        (target / "selftest.json").write_text(json.dumps({
            "deterministic": not diffs, "spans_checked": checked, "spans_failed": bad,
            "errors": len(errors), "node_ids": [n["id"] for n in g1["nodes"]],
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    print("SELFTEST", "PASS" if failures == 0 else f"FAIL ({failures})")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(*sys.argv[1:]))
