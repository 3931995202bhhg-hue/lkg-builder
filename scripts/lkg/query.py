"""Queries over the built graph.

The task asks for at least three genuinely executed queries whose results come
back with their supporting evidence, and for the queries that cannot be answered
to say so. A query here never guesses: it returns matched nodes/edges with the
quotes that justify them, and an explicit ``unresolved`` list otherwise.
"""
from __future__ import annotations

from collections import deque

from .common import norm, short

QUERY_KINDS = ("entity", "neighbors", "path", "relation", "cross_paper", "conflicts",
               "third_party", "single_source")


def _by_label(graph: dict) -> dict[str, list[dict]]:
    index: dict[str, list[dict]] = {}
    for node in graph["nodes"]:
        for name in [node["label"], *node.get("aliases", [])]:
            index.setdefault(norm(name).lower(), []).append(node)
    return index


def _adjacency(graph: dict) -> dict[str, list[tuple[str, dict]]]:
    adj: dict[str, list[tuple[str, dict]]] = {}
    for edge in graph["edges"]:
        adj.setdefault(edge["head"], []).append((edge["tail"], edge))
        adj.setdefault(edge["tail"], []).append((edge["head"], edge))
    return adj


def _evidence_of(nodes: list[dict], edges: list[dict]) -> list[dict]:
    out = []
    for item in nodes + edges:
        out.extend(item.get("evidence") or [])
    return out


def _no_result(question: str, why: str) -> dict:
    return {"question": question, "matched_nodes": [], "matched_edges": [],
            "evidence": [], "answer": "no result: " + why, "unresolved": [why], "status": "no_result"}


def run_query(query: dict, graph: dict) -> dict:
    kind = (query.get("kind") or "").strip()
    question = query.get("question") or kind
    params = query.get("params") or {}
    index = _by_label(graph)
    adj = _adjacency(graph)
    nodes = {n["id"]: n for n in graph["nodes"]}

    if kind == "entity":
        needle = norm(params.get("label") or params.get("name") or "").lower()
        hits = index.get(needle, [])
        if not hits:
            partial = [n for n in graph["nodes"] if needle and needle in norm(n["label"]).lower()]
            hits = partial
        if not hits:
            return _no_result(question, f"no node in the graph is labelled '{needle}'")
        edges = [e for e in graph["edges"] if e["head"] in {h["id"] for h in hits}
                 or e["tail"] in {h["id"] for h in hits}]
        return {"question": question, "matched_nodes": hits, "matched_edges": edges,
                "evidence": _evidence_of(hits, edges),
                "answer": f"{len(hits)} node(s) matched; {len(edges)} incident edge(s)",
                "unresolved": [], "status": "success"}

    if kind == "neighbors":
        needle = norm(params.get("label") or "").lower()
        hits = index.get(needle, [])
        if not hits:
            return _no_result(question, f"no node labelled '{needle}'")
        depth = int(params.get("depth") or 1)
        seen = {h["id"] for h in hits}
        frontier = list(seen)
        edges: list[dict] = []
        for _ in range(max(1, depth)):
            nxt = []
            for nid in frontier:
                for other, edge in adj.get(nid, []):
                    edges.append(edge)
                    if other not in seen:
                        seen.add(other)
                        nxt.append(other)
            frontier = nxt
        matched = [nodes[i] for i in seen if i in nodes]
        return {"question": question, "matched_nodes": matched, "matched_edges": edges,
                "evidence": _evidence_of(matched, edges),
                "answer": f"{len(matched)} node(s) within {depth} hop(s) of '{hits[0]['label']}'",
                "unresolved": [], "status": "success"}

    if kind == "path":
        a = index.get(norm(params.get("from") or "").lower(), [])
        b = index.get(norm(params.get("to") or "").lower(), [])
        if not a or not b:
            return _no_result(question, "one of the endpoints is not in the graph")
        start, goal = a[0]["id"], b[0]["id"]
        prev: dict[str, tuple[str, dict]] = {}
        queue, seen = deque([start]), {start}
        while queue:
            cur = queue.popleft()
            if cur == goal:
                break
            for other, edge in adj.get(cur, []):
                if other not in seen:
                    seen.add(other)
                    prev[other] = (cur, edge)
                    queue.append(other)
        if goal not in seen:
            return _no_result(question, "no path connects the two nodes in this graph")
        chain, cur = [], goal
        while cur != start:
            parent, edge = prev[cur]
            chain.append(edge)
            cur = parent
        chain.reverse()
        path_nodes = [nodes[start]]
        cur = start
        for edge in chain:
            nxt = edge["tail"] if edge["head"] == cur else edge["head"]
            path_nodes.append(nodes[nxt])
            cur = nxt
        return {"question": question, "matched_nodes": path_nodes, "matched_edges": chain,
                "evidence": _evidence_of(path_nodes, chain),
                "answer": f"{len(chain)} edge(s) connect the endpoints", "unresolved": [],
                "status": "success"}

    if kind == "relation":
        rtype = (params.get("type") or "").strip()
        hits = [e for e in graph["edges"] if not rtype or e["type"] == rtype]
        if params.get("cross_paper_only"):
            hits = [e for e in hits if len(e["source_ids"]) > 1]
        if not hits:
            return _no_result(question, f"no edge of type '{rtype}' exists in the graph")
        touched = {e["head"] for e in hits} | {e["tail"] for e in hits}
        matched = [nodes[i] for i in touched if i in nodes]
        return {"question": question, "matched_nodes": matched, "matched_edges": hits,
                "evidence": _evidence_of(matched, hits),
                "answer": f"{len(hits)} edge(s) of type '{rtype}'", "unresolved": [],
                "status": "success"}

    if kind == "cross_paper":
        hits = [n for n in graph["nodes"] if n.get("cross_paper")]
        edges = [e for e in graph["edges"] if len(e["source_ids"]) > 1]
        if not hits and not edges:
            return _no_result(question, "no node or edge is supported by more than one paper; "
                                        "cross-paper identity is therefore unproven")
        return {"question": question, "matched_nodes": hits, "matched_edges": edges,
                "evidence": _evidence_of(hits, edges),
                "answer": f"{len(hits)} node(s) and {len(edges)} edge(s) carry evidence from both papers",
                "unresolved": [], "status": "success"}

    if kind == "conflicts":
        conflicts = graph.get("conflicts") or []
        if not conflicts:
            return _no_result(question, "no cross-paper value conflict was recorded")
        return {"question": question, "matched_nodes": [], "matched_edges": [],
                "evidence": [], "conflicts": conflicts,
                "answer": f"{len(conflicts)} conflict(s) kept rather than resolved", "unresolved": [],
                "status": "success"}

    if kind == "third_party":
        # evidence that is neither the authors' own work nor a direct statement
        hits = [e for e in graph["edges"] if e.get("evidence_type") == "inference"]
        if not hits:
            return _no_result(question, "the graph records no inference-only edge")
        touched = {e["head"] for e in hits} | {e["tail"] for e in hits}
        matched = [nodes[i] for i in touched if i in nodes]
        return {"question": question, "matched_nodes": matched, "matched_edges": hits,
                "evidence": _evidence_of(matched, hits),
                "answer": f"{len(hits)} inference-only edge(s), kept separate from direct evidence",
                "unresolved": [], "status": "success"}

    if kind == "single_source":
        hits = [n for n in graph["nodes"] if len(n["source_ids"]) == 1]
        if not hits:
            return _no_result(question, "every node has evidence from both papers")
        return {"question": question, "matched_nodes": hits, "matched_edges": [],
                "evidence": _evidence_of(hits, []),
                "answer": f"{len(hits)} node(s) rest on a single paper and must not be presented "
                          f"as cross-paper facts", "unresolved": [], "status": "success"}

    return _no_result(question, f"unknown query kind '{kind}'; supported: {list(QUERY_KINDS)}")


def default_queries(graph: dict) -> list[dict]:
    """Three queries every run can answer from its own graph."""
    queries = [
        {"qid": "Q1", "kind": "cross_paper",
         "question": "Which objects are attested in both papers, and on what evidence?",
         "params": {}},
        {"qid": "Q2", "kind": "relation",
         "question": "Which comparative relations (outperforms/underperforms) does the corpus state?",
         "params": {"type": "outperforms"}},
        {"qid": "Q3", "kind": "conflicts",
         "question": "Where do the papers report different values for the same object, and under which conditions?",
         "params": {}},
        {"qid": "Q4", "kind": "single_source",
         "question": "Which nodes rest on one paper only and must not be read as cross-paper facts?",
         "params": {}},
        {"qid": "Q5", "kind": "relation",
         "question": "Which methods are reported with a measured metric, and with what evidence?",
         "params": {"type": "reports"}},
    ]
    return queries


def run_all(queries: list[dict], graph: dict) -> dict:
    results = []
    for i, query in enumerate(queries):
        q = dict(query)
        q.setdefault("qid", f"Q{i + 1}")
        out = run_query(q, graph)
        out["qid"] = q["qid"]
        out["kind"] = q.get("kind")
        out["params"] = q.get("params") or {}
        results.append(out)
    executed = sum(1 for r in results if r["status"] == "success")
    return {
        "queries": results,
        "counts": {"total": len(results), "executed": executed,
                   "no_result": len(results) - executed},
        "note": "every result carries the paragraph ids and quotes that produced it",
    }


def summarise(results: dict, limit: int = 3) -> str:
    lines = []
    for r in results["queries"]:
        lines.append(f"[{r['qid']}] {r['question']}")
        lines.append(f"    -> {r['status']}: {r['answer']}")
        for ev in r["evidence"][:limit]:
            lines.append(f"       evidence {ev['pid']} [{ev['start']}-{ev['end']}]: {short(ev['quote'], 120)}")
    return "\n".join(lines)
