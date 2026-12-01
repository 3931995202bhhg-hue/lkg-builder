"""lkg-builder CLI.

    ingest      case directory -> corpus.json (normalised, offset-addressable paragraphs)
    paragraphs  browse the corpus: outline, grep, one source
    find        locate the exact sentence that supports what you want to claim
    check       run every gate without writing a graph (fast repair loop)
    build       verify claims, build the graph, run queries, export, render, write result.json
    query       ad-hoc query against a built graph
    run         ingest + build in one command, with auto-proposed claims if none are supplied
    audit       re-read a result.json and score its coverage
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lkg import autoclaim, candidates as candidates_mod, graph as graph_mod, ingest as ingest_mod  # noqa: E402
from lkg import query as query_mod, report  # noqa: E402
from lkg.common import (NORM_VERSION, file_sha256, norm, read_json, short, write_json)  # noqa: E402


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_corpus(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"corpus not found: {p}; run `ingest` first")
    return read_json(p)


def cmd_ingest(a: argparse.Namespace) -> int:
    corpus = ingest_mod.ingest(Path(a.input), Path(a.out), case_id=a.case_id)
    print(f"papers={len(corpus['papers'])} paragraphs={len(corpus['paragraphs'])} "
          f"warnings={len(corpus['warnings'])} -> {a.out}")
    for paper in corpus["papers"]:
        print(f"  {paper['short']}: {paper.get('doi') or paper.get('title')} "
              f"({paper['paragraphs']} paragraphs, {paper['chars']} chars)")
    for warning in corpus["warnings"]:
        print(f"  ! {warning}")
    return 0


def cmd_paragraphs(a: argparse.Namespace) -> int:
    corpus = _load_corpus(a.corpus)
    rows = corpus["paragraphs"]
    if a.source:
        rows = [r for r in rows if r["source_short"].lower() == a.source.lower()
                or r["source_id"].lower() == a.source.lower()]
    if a.grep:
        pattern = re.compile(a.grep, re.I)
        rows = [r for r in rows if pattern.search(r["text"])]
    if a.outline:
        for r in rows:
            print(f"{r['pid']:<28} {r['chars']:>5}  {short(r['text'], 110)}")
        return 0
    for r in rows[: a.limit]:
        print(f"--- {r['pid']} [{r.get('section') or '-'}] ({r['chars']} chars)")
        print(r["text"] if not a.brief else short(r["text"], 400))
    print(f"({len(rows)} paragraph(s))")
    return 0


def cmd_find(a: argparse.Namespace) -> int:
    corpus = _load_corpus(a.corpus)
    rows = corpus["paragraphs"]
    if a.source:
        rows = [r for r in rows if r["source_short"].lower() == a.source.lower()]
    needle = norm(a.query).lower()
    scored = []
    for r in rows:
        text = r["text"]
        pos = text.lower().find(needle)
        if pos >= 0:
            start = max(0, pos - 120)
            end = min(len(text), pos + len(needle) + 120)
            scored.append((0, r, text[start:end]))
        else:
            tokens = [t for t in re.findall(r"\w+", needle) if len(t) > 3]
            hits = sum(1 for t in tokens if t in text.lower())
            if tokens and hits:
                scored.append((1 - hits / len(tokens), r, short(text, 240)))
    scored.sort(key=lambda x: x[0])
    for score, r, snippet in scored[: a.k]:
        print(f"--- {r['pid']} [{r.get('section') or '-'}] score={1 - score:.2f}")
        print(f"    {snippet}")
    print(f"({len(scored)} candidate paragraph(s))")
    return 0


def cmd_candidates(a: argparse.Namespace) -> int:
    corpus = _load_corpus(a.corpus)
    draft = candidates_mod.propose(corpus)
    write_json(Path(a.out), draft)
    print(f"candidates: {draft['stats']['entities']} entities, {draft['stats']['relations']} relations, "
          f"{draft['stats']['merge_candidates']} merge candidate(s) from "
          f"{draft['stats']['paragraphs_scanned']} paragraphs -> {a.out}")
    print("every item is confidence=low: delete what you cannot defend, repair quotes with check")
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    corpus = _load_corpus(a.corpus)
    claims = read_json(a.claims)
    problems, resolved = graph_mod.validate(claims, corpus)
    counts = {"errors": sum(1 for p in problems if p["level"] == "error"),
              "warnings": sum(1 for p in problems if p["level"] == "warning")}
    for p in problems:
        print(f"{p['level'].upper():<7} {p['code']} {p['message']}")
    print(f"# {len(claims.get('entities') or [])} entities, "
          f"{len(claims.get('relations') or [])} relations -> "
          f"{counts['errors']} error(s), {counts['warnings']} warning(s)")
    return 1 if counts["errors"] else 0


def _queries_for(claims: dict, corpus: dict, graph: dict) -> list[dict]:
    declared = claims.get("queries") or []
    if declared:
        return declared
    return query_mod.default_queries(graph)


def _change_log(prior: dict | None, graph: dict) -> list[dict]:
    if not prior:
        return []
    before_nodes = {n["id"] for n in prior.get("nodes", [])}
    before_edges = {e["id"] for e in prior.get("edges", [])}
    after_nodes = {n["id"] for n in graph["nodes"]}
    after_edges = {e["id"] for e in graph["edges"]}
    log = [{"kind": "nodes_added", "count": len(after_nodes - before_nodes),
            "ids": sorted(after_nodes - before_nodes)[:50]},
           {"kind": "nodes_kept", "count": len(after_nodes & before_nodes)},
           {"kind": "nodes_dropped", "count": len(before_nodes - after_nodes),
            "ids": sorted(before_nodes - after_nodes)[:50]},
           {"kind": "edges_added", "count": len(after_edges - before_edges)},
           {"kind": "edges_kept", "count": len(after_edges & before_edges)},
           {"kind": "edges_dropped", "count": len(before_edges - after_edges)}]
    prior_merges = {(m["canonical"], tuple(m["merged"])) for m in prior.get("merges", [])}
    new_merges = [m for m in graph["merges"] if (m["canonical"], tuple(m["merged"])) not in prior_merges]
    if new_merges:
        log.append({"kind": "merges_added", "count": len(new_merges),
                    "merges": [{"canonical": m["canonical"], "merged": m["merged"]}
                               for m in new_merges]})
    kept_ids = len(after_nodes & before_nodes)
    log.append({"kind": "id_stability", "kept_node_ids": kept_ids,
                "note": "node ids are content-addressed over (type, normalised label), so a node "
                        "that means the same thing keeps its id when a paper is added"})
    return log


def cmd_build(a: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    corpus = _load_corpus(a.corpus)
    claims = read_json(a.claims)
    case = read_json(a.case) if a.case and Path(a.case).exists() else {}
    if not corpus.get("case_id") and case.get("case_id"):
        corpus["case_id"] = case["case_id"]

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    problems, resolved = graph_mod.validate(claims, corpus)
    graph = graph_mod.build(claims, corpus, problems, resolved)

    queries = _queries_for(claims, corpus, graph)
    qres = query_mod.run_all(queries, graph)
    if len(qres["queries"]) < 3:
        for extra in query_mod.default_queries(graph)[len(qres["queries"]):]:
            qres["queries"].append({**query_mod.run_query(extra, graph),
                                    "qid": extra["qid"], "kind": extra["kind"],
                                    "params": extra.get("params") or {}})
        qres["counts"]["total"] = len(qres["queries"])
        qres["counts"]["executed"] = sum(1 for r in qres["queries"] if r["status"] == "success")

    prior = read_json(a.prior) if a.prior and Path(a.prior).exists() else None
    change_log = _change_log(prior, graph)

    validation = {"counts": {"errors": sum(1 for p in problems if p["level"] == "error"),
                             "warnings": sum(1 for p in problems if p["level"] == "warning")},
                  "problems": problems, "normalisation": NORM_VERSION}
    write_json(out / "validation.json", validation)
    graph_mod.export(graph, out, graphml=not getattr(a, "no_graphml", False))
    write_json(out / "queries.json", qres)

    run_meta = {"created_at": now(),
                "corpus_inputs": [f["path"] for f in corpus.get("files", [])],
                "corpus_sha256": file_sha256(Path(a.corpus)),
                "claims_sha256": file_sha256(Path(a.claims)),
                "n_paragraphs": len(corpus["paragraphs"]),
                "n_papers": len(corpus["papers"]),
                "engine": "lkg-builder/1.0.0"}

    result = report.build_result(case, corpus, graph, qres, validation, run_meta, out, change_log)
    if not getattr(a, "no_render", False):
        try:
            from lkg import render          # Pillow is optional; import only when drawing
            render.render_all(graph, qres, out / "figures")
        except Exception as exc:  # a figure must never take the result down
            result["status_reasons"].append(f"figures skipped: {type(exc).__name__}: {exc}")
    wall = time.perf_counter() - t0
    run_meta["wall_time_s"] = round(wall, 2)
    result["run"] = run_meta
    try:
        import validate_schema
        schema = read_json(Path(__file__).resolve().parent.parent / "templates" / "result.schema.json")
        schema_errors = validate_schema.validate(result, schema, schema)
        result["validation"]["schema_errors"] = schema_errors
        if schema_errors:
            result["status_reasons"].append(f"{len(schema_errors)} result schema error(s)")
    except Exception as exc:
        result["validation"]["schema_errors"] = [f"schema check unavailable: {type(exc).__name__}"]
    report.write_result(result, out)

    print(f"STATUS={result['status']} nodes={graph['stats']['nodes']} edges={graph['stats']['edges']} "
          f"cross_paper={graph['stats']['cross_paper_nodes']} merges={graph['stats']['merges']} "
          f"queries={qres['counts']['executed']}/{qres['counts']['total']} "
          f"errors={validation['counts']['errors']} warnings={validation['counts']['warnings']}")
    print(f"-> {out / 'result.json'}  ({wall:.2f}s)")
    for p in problems:
        if p["level"] == "error":
            print(f"  ERROR {p['code']} {p['message'][:200]}")
    audit = report.audit(result)
    print(f"  self-audit: {audit['total']}/100 ({audit['grade']})")
    return 0


def cmd_query(a: argparse.Namespace) -> int:
    graph = read_json(a.graph)
    params = {}
    for pair in a.param or []:
        k, _, v = pair.partition("=")
        params[k] = v
    q = {"kind": a.kind, "question": a.question or a.kind, "params": params}
    res = query_mod.run_query(q, graph)
    print(query_mod.summarise({"queries": [res], "counts": {}}, limit=5))
    return 0 if res["status"] == "success" else 1


def _write_failure_result(out: Path, case: dict, reason: str, corpus: dict | None = None) -> None:
    """A run that cannot build the graph still owes the platform a readable result.json."""
    result = {
        "case_id": (case or {}).get("case_id") or (corpus or {}).get("case_id"),
        "skill": {"name": "lkg-builder", "version": "1.0.0", "entrypoint": "scripts/cli.py",
                  "normalisation": NORM_VERSION},
        "status": "unable",
        "status_reasons": [reason],
        "task": (case or {}).get("task") or "",
        "graph": {"nodes": 0, "edges": 0},
        "entities": [], "relations": [],
        "queries": {"queries": [], "counts": {"total": 0, "executed": 0, "no_result": 0}},
        "answers": [], "merges": [], "non_merges": [], "conflicts": [],
        "sources": [{k: p.get(k) for k in ("source_id", "short", "doi", "title")}
                    for p in (corpus or {}).get("papers", [])],
        "uncertainty": [reason],
        "limits": ["no graph was built: the input could not be read as a corpus"],
        "validation": {"counts": {"errors": 1, "warnings": 0}, "problems": []},
        "run": {"created_at": now()},
        "change_log": [], "figures": [],
        "output_contract": (case or {}).get("output_contract") or {},
        "contract_values": {}, "contract_unmapped": list(((case or {}).get("output_contract") or {}).keys()),
    }
    out.mkdir(parents=True, exist_ok=True)
    report.write_result(result, out)


def cmd_run(a: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    inp = Path(a.input)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work) if a.work else out.parent / "work"
    work.mkdir(parents=True, exist_ok=True)

    case_path = Path(a.case) if a.case else inp / "case.json"
    case = read_json(case_path) if case_path.exists() else {}
    corpus_path = work / "corpus.json"
    try:
        corpus = ingest_mod.ingest(inp, corpus_path, case_id=case.get("case_id") or inp.name)
    except Exception as exc:
        reason = f"ingest failed: {type(exc).__name__}: {exc}"
        print(f"ERROR {reason}")
        _write_failure_result(out, case, reason)
        return 1
    print(f"ingest: {len(corpus['papers'])} paper(s), {len(corpus['paragraphs'])} paragraphs")
    if not corpus["paragraphs"]:
        reason = ("no paragraphs could be extracted from /input; supported material is JSON "
                  "paragraph records or JATS XML with <p id> elements" +
                  ("; " + "; ".join(corpus.get("warnings") or []) if corpus.get("warnings") else ""))
        print(f"ERROR {reason}")
        _write_failure_result(out, case, reason, corpus)
        return 1

    claims_path = Path(a.claims) if a.claims else inp / "claims.json"
    try:
        if claims_path.exists():
            claims = read_json(claims_path)
            print(f"claims: {claims_path} ({len(claims.get('entities') or [])} entities)")
        else:
            claims = candidates_mod.propose(corpus)
            claims_path = work / "claims.candidates.json"
            write_json(claims_path, claims)
            print(f"claims: none supplied, {len(claims['entities'])} auto-proposed (low confidence) "
                  f"-> {claims_path}")
    except Exception as exc:
        reason = f"claims could not be read ({type(exc).__name__}: {exc}); rebuilding from a proposal"
        print(f"WARNING {reason}")
        claims = candidates_mod.propose(corpus)
        claims_path = work / "claims.candidates.json"
        write_json(claims_path, claims)

    try:
        rc = cmd_build(argparse.Namespace(corpus=str(corpus_path), claims=str(claims_path),
                                          case=str(case_path) if case_path.exists() else None,
                                          out=str(out), prior=a.prior, no_render=a.no_render,
                                          no_graphml=a.no_graphml))
    except Exception as exc:
        reason = f"build failed: {type(exc).__name__}: {exc}"
        print(f"ERROR {reason}")
        _write_failure_result(out, case, reason, corpus)
        return 1
    if rc == 0:
        print(f"run finished in {time.perf_counter() - t0:.2f}s")
    return rc


def cmd_audit(a: argparse.Namespace) -> int:
    result = read_json(a.result)
    audit = report.audit(result)
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lkg-builder", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="case directory -> corpus.json")
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--case-id", default=None)
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("paragraphs", help="browse normalised paragraphs")
    p.add_argument("--corpus", required=True)
    p.add_argument("--source", default=None)
    p.add_argument("--grep", default=None)
    p.add_argument("--outline", action="store_true")
    p.add_argument("--brief", action="store_true")
    p.add_argument("--limit", type=int, default=12)
    p.set_defaults(func=cmd_paragraphs)

    p = sub.add_parser("find", help="locate the sentence for a phrase")
    p.add_argument("--corpus", required=True)
    p.add_argument("--query", required=True)
    p.add_argument("--source", default=None)
    p.add_argument("-k", type=int, default=3)
    p.set_defaults(func=cmd_find)

    p = sub.add_parser("candidates", help="draft claims from every paragraph (low confidence)")
    p.add_argument("--corpus", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_candidates)

    p = sub.add_parser("check", help="run the gates without building")
    p.add_argument("--corpus", required=True)
    p.add_argument("--claims", required=True)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("build", help="verify, build, query, export, render")
    p.add_argument("--corpus", required=True)
    p.add_argument("--claims", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--case", default=None)
    p.add_argument("--prior", default=None, help="previous graph.json, for the incremental change log")
    p.add_argument("--no-graphml", action="store_true", help="skip the GraphML export")
    p.add_argument("--no-render", action="store_true")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("query", help="ad-hoc query against a graph")
    p.add_argument("--graph", required=True)
    p.add_argument("--kind", required=True,
                   choices=list(query_mod.QUERY_KINDS))
    p.add_argument("--question", default=None)
    p.add_argument("--param", action="append", default=[])
    p.set_defaults(func=cmd_query)

    p = sub.add_parser("run", help="ingest + build in one command")
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--work", default=None)
    p.add_argument("--case", default=None)
    p.add_argument("--claims", default=None)
    p.add_argument("--prior", default=None)
    p.add_argument("--no-render", action="store_true")
    p.add_argument("--no-graphml", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("audit", help="score a result.json")
    p.add_argument("--result", required=True)
    p.set_defaults(func=cmd_audit)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
