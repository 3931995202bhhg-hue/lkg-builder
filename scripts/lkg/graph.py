"""Graph construction, gates and exports.

The rule the whole skill is built around: a node or an edge exists only when a
verbatim quote from a named paragraph supports it. ``build`` refuses to invent
offsets — it re-locates every quote in the corpus text and fails loudly when a
quote is not there. Merges are held to the same standard: an alias is merged only
when a quoted passage actually uses that alias for that object.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from xml.sax.saxutils import escape

from .common import (NORM_VERSION, digest, edge_id, locate, nearest, node_id, norm,
                     read_json, short, slug, write_json)

ENTITY_TYPES = {
    "researcher": "a person credited with the work",
    "method": "a technique, model architecture or procedure",
    "material": "a physical/chemical material, sample or compound",
    "task": "a problem being solved or a benchmark task",
    "dataset": "a dataset, corpus or benchmark set",
    "metric": "a measured quantity with a value and unit",
    "result": "a reported outcome or conclusion",
    "tool": "software, instrument or assay platform",
    "concept": "a scientific concept that is not one of the above",
}

RELATIONS = {
    "uses": ("method", "material/tool/dataset/concept", "the head employs the tail"),
    "evaluated_on": ("method", "dataset/task", "the head was measured on the tail"),
    "outperforms": ("method", "method", "the head scores better than the tail"),
    "underperforms": ("method", "method", "the head scores worse than the tail"),
    "compares_with": ("method", "method", "the head is compared against the tail"),
    "improves": ("method", "method", "the head is a modification of the tail"),
    "reports": ("method/result", "metric", "the head reports the tail value"),
    "supports": ("result", "result/concept", "the head is evidence for the tail"),
    "contradicts": ("result", "result/concept", "the head conflicts with the tail"),
    "part_of": ("concept", "concept", "the head is a component of the tail"),
    "same_as": ("concept", "concept", "two denomination of one object, with evidence"),
    "derived_from": ("result", "result", "the head is computed from the tail"),
    "authored_by": ("concept", "researcher", "the head is credited to the tail"),
}

ALLOWED = [
    ("uses", "method", {"material", "tool", "dataset", "concept", "method"}),
    ("evaluated_on", "method", {"dataset", "task"}),
    ("outperforms", "method", {"method", "concept", "material"}),
    ("underperforms", "method", {"method", "concept", "material"}),
    ("compares_with", {"method", "concept"}, {"method", "concept"}),
    ("improves", "method", {"method", "concept"}),
    ("reports", {"method", "result"}, {"metric"}),
    ("supports", "result", {"result", "concept"}),
    ("contradicts", "result", {"result", "concept"}),
    ("part_of", "concept", {"concept", "method", "task"}),
    ("same_as", {"concept", "material", "method"}, {"concept", "material", "method"}),
    ("derived_from", "result", {"result"}),
    ("authored_by", {"concept", "method", "result", "material"}, {"researcher"}),
]


def _paras(corpus: dict) -> dict[str, dict]:
    return {p["pid"]: p for p in corpus["paragraphs"]}


def _norm_label(label: str) -> str:
    return norm(label).lower().replace("-", " ").replace("  ", " ").strip()


def _label_supported(label: str, quote: str) -> bool:
    """Does the quote actually show this object?

    A verbatim occurrence always counts. A descriptive label ("500 ppm NaCl feed",
    "graphene oxide membrane (GO-1)") also counts when every number in it appears in
    the quote and at least 80% of its words do — that is the weakest reading that
    still forbids inventing a value.
    """
    import re
    l, q = norm(label).lower(), norm(quote).lower()
    if l and l in q:
        return True
    tokens = [t for t in re.findall(r"[a-z0-9][a-z0-9.+/-]*", l) if len(t) > 1]
    if not tokens:
        return False
    numbers = [t for t in tokens if any(c.isdigit() for c in t)]
    if any(n not in q for n in numbers):
        return False
    return sum(1 for t in tokens if t in q) / len(tokens) >= 0.8


class Problems:
    def __init__(self):
        self.items: list[dict] = []

    def add(self, level: str, code: str, message: str, **ctx) -> None:
        self.items.append({"level": level, "code": code, "message": message, **ctx})

    def error(self, code, message, **ctx):
        self.add("error", code, message, **ctx)

    def warning(self, code, message, **ctx):
        self.add("warning", code, message, **ctx)

    def counts(self) -> dict:
        return {"errors": sum(1 for p in self.items if p["level"] == "error"),
                "warnings": sum(1 for p in self.items if p["level"] == "warning")}


def _bind_evidence(ev: dict, paras: dict[str, dict], problems: Problems, who: str) -> dict | None:
    pid = (ev.get("pid") or ev.get("paragraph_id") or "").strip()
    quote = ev.get("quote") or ""
    if not pid:
        problems.error("E100", f"{who}: evidence without paragraph id")
        return None
    para = paras.get(pid)
    if para is None:
        problems.error("E101", f"{who}: paragraph '{pid}' does not exist in the corpus",
                       hint="run `cli.py paragraphs --outline` to list real paragraph ids")
        return None
    span = locate(para["text"], quote)
    if span is None:
        near = nearest(para["text"], quote)
        problems.error("E001", f"{who}: quote is not a verbatim substring of {pid}; "
                               f"closest spans: {[(n['start'], n['end'], n['text'][:60]) for n in near]}",
                       pid=pid, quote=short(quote, 120), nearest=near)
        return None
    start, end = span
    return {"source_id": para["source_id"], "pid": pid, "paragraph_id": para["jats_id"],
            "section": para.get("section"), "quote": norm(quote),
            "start": start, "end": end, "chars": end - start}


def validate(claims: dict, corpus: dict) -> tuple[list[dict], dict]:
    """All gates. Returns (problems, resolved) where resolved holds bound evidence."""
    paras = _paras(corpus)
    problems = Problems()
    entities = claims.get("entities") or []
    relations = claims.get("relations") or []

    resolved_entities: dict[str, dict] = {}
    for i, ent in enumerate(entities):
        eid = ent.get("eid") or f"E{i + 1:02d}"
        if eid in resolved_entities:
            problems.error("E200", f"duplicate entity id {eid}")
            continue
        etype = (ent.get("type") or "").strip()
        label = norm(ent.get("label") or "")
        if etype not in ENTITY_TYPES:
            problems.error("E201", f"{eid}: entity type '{etype}' is not in the controlled list "
                                   f"{sorted(ENTITY_TYPES)}")
        if not label:
            problems.error("E202", f"{eid}: empty label")
        evs = []
        for ev in ent.get("evidence") or []:
            bound = _bind_evidence(ev, paras, problems, f"{eid} ({label})")
            if bound:
                evs.append(bound)
        if not evs:
            problems.error("E203", f"{eid} ({label}): no verified evidence span")
        else:
            # the label (or one alias) must be shown by its own evidence
            aliases = [label] + [norm(a) for a in (ent.get("aliases") or [])]
            if not any(_label_supported(a, ev["quote"]) for a in aliases if a for ev in evs):
                problems.error("E204", f"{eid} ({label}): the quote shows neither the label nor an alias, "
                                       f"so it does not establish this object")
        resolved_entities[eid] = {**ent, "eid": eid, "label": label,
                                  "norm_label": _norm_label(label), "evidence": evs}
        if etype == "metric" and ent.get("value") is not None:
            value = ent.get("value")
            forms = {str(value)}
            try:
                if float(value).is_integer():
                    forms.add(str(int(float(value))))
            except (TypeError, ValueError):
                pass
            if not any(f in e["quote"] for e in evs for f in forms):
                problems.error("E205", f"{eid} ({label}): declared value {value} does not occur in the "
                                       f"evidence quote, so the quote does not report that value")

    resolved_relations: list[dict] = []
    for i, rel in enumerate(relations):
        rid = rel.get("rid") or f"R{i + 1:02d}"
        rtype = (rel.get("type") or "").strip()
        head, tail = rel.get("head"), rel.get("tail")
        if rtype not in RELATIONS:
            problems.error("E300", f"{rid}: relation '{rtype}' is not in the controlled vocabulary "
                                   f"{sorted(RELATIONS)}")
            continue
        if head not in resolved_entities or tail not in resolved_entities:
            problems.error("E301", f"{rid}: head/tail must reference existing entities",
                           head=head, tail=tail)
            continue
        htype = resolved_entities[head]["type"]
        ttype = resolved_entities[tail]["type"]
        ok = False
        for allowed_type, hset, tset in ALLOWED:
            if allowed_type == rtype and htype in hset and ttype in tset:
                ok = True
                break
        if not ok:
            problems.error("E302", f"{rid}: relation '{rtype}' cannot join {htype} -> {ttype}; "
                                   f"see references/relation-vocabulary.json")
        evs = []
        for ev in rel.get("evidence") or []:
            bound = _bind_evidence(ev, paras, problems, f"{rid} ({rtype})")
            if bound:
                evs.append(bound)
        if not evs:
            problems.error("E303", f"{rid} ({rtype}): no verified evidence span")
        if (rel.get("evidence_type") or "direct") not in ("direct", "inference"):
            problems.error("E304", f"{rid}: evidence_type must be direct or inference")
        if rel.get("evidence_type") == "inference":
            problems.warning("W300", f"{rid}: relation is an inference, not stated directly; "
                                     f"keep it only if the report separates direct from inferred")
        if rtype in ("outperforms", "underperforms") and rel.get("evidence_type") != "inference" \
                and not any(
                e for e in evs if any(tok in e["quote"].lower() for tok in
                                      ("outperform", "better", "worse", "higher", "lower", "improv", "beat"))):
            problems.warning("W301", f"{rid}: comparative relation without comparative wording in the quote")
        resolved_relations.append({**rel, "rid": rid, "type": rtype,
                                   "head": head, "tail": tail, "evidence": evs,
                                   "conditions": rel.get("conditions") or [],
                                   "evidence_type": rel.get("evidence_type") or "direct"})

    # merges ---------------------------------------------------------------
    merges = []
    for i, m in enumerate(claims.get("merges") or []):
        canonical = m.get("canonical")
        merged = m.get("merged") or []
        if canonical not in resolved_entities or any(x not in resolved_entities for x in merged):
            problems.error("E400", f"merge #{i + 1}: canonical/merged ids must be existing entities")
            continue
        aliases = [resolved_entities[x]["label"] for x in merged]
        target = resolved_entities[canonical]["label"]
        evs = []
        for ev in m.get("evidence") or []:
            bound = _bind_evidence(ev, paras, problems, f"merge {aliases}->{target}")
            if bound:
                evs.append(bound)
        if not evs:
            problems.error("E401", f"merge {aliases} -> {target}: no evidence that the alias is used "
                                   f"for this object; a merge without a quoted occurrence is a guess")
        else:
            joined = " ".join(e["quote"].lower() for e in evs)
            if not any(a.lower() in joined for a in aliases):
                problems.error("E402", f"merge {aliases} -> {target}: the quoted passage never uses "
                                       f"the alias, so it does not justify the merge")
            if target.lower() not in joined:
                problems.warning("W400", f"merge {aliases} -> {target}: the quote does not contain the "
                                         f"canonical label; show the passage that equates the two")
            # anti over-merge: differing qualifiers in the evidence
            quals = ("different dataset", "different sample", "unlike", "whereas", "however",
                     "not comparable", "different condition")
            if any(q in joined for q in quals):
                problems.warning("W401", f"merge {aliases} -> {target}: the evidence mentions a "
                                         f"difference; check these are the same object")
        merges.append({"canonical": canonical, "merged": merged, "basis": norm(m.get("basis") or ""),
                       "evidence": evs, "confidence": m.get("confidence") or "medium"})

    non_merges = []
    for i, nm in enumerate(claims.get("non_merges") or []):
        ids = nm.get("entities") or []
        if len(ids) < 2 or any(x not in resolved_entities for x in ids):
            problems.error("E500", f"non-merge #{i + 1}: needs >=2 existing entity ids")
            continue
        if not norm(nm.get("reason") or ""):
            problems.error("E501", f"non-merge #{i + 1}: a non-merge must state why the objects differ")
        non_merges.append({"entities": ids,
                           "labels": [resolved_entities[x]["label"] for x in ids],
                           "reason": norm(nm.get("reason") or ""),
                           "evidence": nm.get("evidence") or []})
    decided_pairs = {frozenset(m["merged"] + [m["canonical"]]) for m in merges}
    decided_pairs |= {frozenset(nm["entities"][:2]) for nm in non_merges}

    # near-duplicate labels that were never merged --------------------------
    # identical (type, normalised label) collapses to one node automatically;
    # what needs a decision is a *different* spelling of the same object
    # (COF-1 / COF1 / covalent organic framework 1), which is where silent
    # duplicate nodes come from.
    import difflib
    ids = sorted(resolved_entities)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            ea, eb = resolved_entities[a], resolved_entities[b]
            if ea["type"] != eb["type"] or ea["norm_label"] == eb["norm_label"]:
                continue
            if ea["type"] == "metric":
                continue          # two metrics with different labels are different measurements
            ratio = difflib.SequenceMatcher(None, ea["norm_label"], eb["norm_label"]).ratio()
            if ratio < 0.75:
                continue
            if frozenset([a, b]) in decided_pairs:
                continue
            problems.warning("W402", f"{a} ('{ea['label']}') and {b} ('{eb['label']}') look like the same "
                                     f"object (similarity {ratio:.2f}) but are not merged: merge them with a "
                                     f"quoted basis, or record a non_merge reason if they are distinct")

    resolved = {"entities": resolved_entities, "relations": resolved_relations,
                "merges": merges, "non_merges": non_merges}
    return problems.items, resolved


def build(claims: dict, corpus: dict, problems: list[dict], resolved: dict) -> dict:
    paras = _paras(corpus)
    entities = resolved["entities"]
    alias: dict[str, str] = {}
    for m in resolved["merges"]:
        for x in m["merged"]:
            alias[x] = m["canonical"]

    def canon(eid: str) -> str:
        return alias.get(eid, eid)

    nodes: dict[str, dict] = {}
    groups: dict[str, list[str]] = {}
    for eid in entities:
        groups.setdefault(canon(eid), []).append(eid)
    for cid, members in groups.items():
        ent = entities[cid]
        nid = node_id(ent["type"], ent["norm_label"])
        node = nodes.setdefault(nid, {
            "id": nid, "type": ent["type"], "label": ent["label"],
            "normalised_label": ent["norm_label"], "aliases": [], "alias_ids": [],
            "source_ids": [], "evidence": [], "confidence": ent.get("confidence") or "high",
            "value": ent.get("value"), "unit": ent.get("unit"),
        })
        for eid in members:
            member = entities[eid]
            if member.get("value") is not None and node.get("value") is None:
                node["value"], node["unit"] = member.get("value"), member.get("unit")
            if member["label"] != node["label"] and member["label"] not in node["aliases"]:
                node["aliases"].append(member["label"])
            if eid != cid:
                node["alias_ids"].append(eid)
            for ev in member["evidence"]:
                if (ev["pid"], ev["quote"]) not in {(e["pid"], e["quote"]) for e in node["evidence"]}:
                    node["evidence"].append(ev)
                if ev["source_id"] not in node["source_ids"]:
                    node["source_ids"].append(ev["source_id"])
            node["confidence"] = _weaker(node["confidence"], member.get("confidence") or "high")

    edges: dict[str, dict] = {}
    for rel in resolved["relations"]:
        h, t = canon(rel["head"]), canon(rel["tail"])
        hn = node_id(entities[h]["type"], entities[h]["norm_label"])
        tn = node_id(entities[t]["type"], entities[t]["norm_label"])
        if hn not in nodes or tn not in nodes:
            continue
        eid = edge_id(rel["type"], hn, tn)
        edge = edges.setdefault(eid, {
            "id": eid, "type": rel["type"], "head": hn, "tail": tn,
            "label": f"{nodes[hn]['label']} {rel['type']} {nodes[tn]['label']}",
            "evidence": [], "conditions": [], "evidence_type": rel["evidence_type"],
            "confidence": rel.get("confidence") or "high", "source_ids": [],
        })
        for ev in rel["evidence"]:
            if ev["quote"] not in {e["quote"] for e in edge["evidence"]}:
                edge["evidence"].append(ev)
            if ev["source_id"] not in edge["source_ids"]:
                edge["source_ids"].append(ev["source_id"])
        for cond in rel["conditions"]:
            if cond not in edge["conditions"]:
                edge["conditions"].append(cond)

    # cross-paper structure ---------------------------------------------------
    for node in nodes.values():
        node["cross_paper"] = len(node["source_ids"]) > 1
        node["document_frequency"] = sum(1 for p in paras.values()
                                         if node["label"].lower() in p["text"].lower())
    cross_nodes = [n for n in nodes.values() if n["cross_paper"]]
    cross_edges = [e for e in edges.values() if len(e["source_ids"]) > 1]

    # conflicts: one subject/relation with different values across papers -----
    conflicts = []
    by_key: dict[tuple, list[dict]] = {}
    for edge in edges.values():
        if edge["type"] != "reports":
            continue
        for ev in edge["evidence"]:
            pairs = _metric_pairs(ev["quote"])
            if pairs:
                by_key.setdefault((edge["head"], edge["type"]), []).append(
                    {"pairs": pairs, "edge": edge["id"], "source_id": ev["source_id"],
                     "pid": ev["pid"], "quote": ev["quote"]})
    for (head, rtype), rows in by_key.items():
        per_unit: dict[str, dict[str, list[dict]]] = {}
        for row in rows:
            for value, unit in row["pairs"]:
                per_unit.setdefault(unit, {}).setdefault(f"{value:g}", []).append(row)
        differ = {u: v for u, v in per_unit.items()
                  if len(v) > 1 and len({r["source_id"] for rs in v.values() for r in rs}) > 1}
        if differ:
            conflicts.append({
                "kind": "cross_paper_value_conflict", "head": head,
                "head_label": nodes[head]["label"] if head in nodes else head,
                "relation": rtype,
                "values": [{"value": f"{v} {u}", "source_id": r["source_id"], "pid": r["pid"],
                            "quote": short(r["quote"], 220)}
                           for u, variants in differ.items() for v, rs in variants.items() for r in rs],
                "metrics": {u: sorted(v) for u, v in differ.items()},
                "note": "the same subject reports different values for the same metric in different "
                        "papers; each value keeps its own quote and condition, and nothing is averaged",
            })

    for item in problems:
        if item["level"] == "error":
            break
    else:
        for paper in corpus["papers"]:
            have = [n for n in nodes.values() if paper["source_id"] in n["source_ids"]]
            if not have:
                problems.append({"level": "warning", "code": "W500",
                                 "message": f"paper {paper['short']} ({paper.get('doi') or paper.get('title')}) "
                                            f"has no node in the graph"})
        if not cross_nodes:
            problems.append({"level": "warning", "code": "W501",
                             "message": "no node is supported by both papers: the graph is two graphs in one "
                                        "file, which the task explicitly warns against"})

    graph = {
        "case_id": corpus.get("case_id"),
        "normalisation": NORM_VERSION,
        "papers": corpus["papers"],
        "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
        "edges": sorted(edges.values(), key=lambda e: e["id"]),
        "merges": resolved["merges"],
        "non_merges": resolved["non_merges"],
        "conflicts": conflicts,
        "stats": {
            "nodes": len(nodes), "edges": len(edges),
            "cross_paper_nodes": len(cross_nodes), "cross_paper_edges": len(cross_edges),
            "merges": len(resolved["merges"]), "non_merges": len(resolved["non_merges"]),
            "novel_merges": sum(1 for m in resolved["merges"] if m["confidence"] != "high"),
            "evidence_spans": sum(len(n["evidence"]) for n in nodes.values()) +
                               sum(len(e["evidence"]) for e in edges.values()),
            "conflicts": len(conflicts),
            "per_type": _count(n["type"] for n in nodes.values()),
            "per_relation": _count(e["type"] for e in edges.values()),
            "per_source": _count(s for n in nodes.values() for s in n["source_ids"]),
        },
    }
    return graph


def _weaker(a: str, b: str) -> str:
    order = {"high": 3, "medium": 2, "low": 1}
    return a if order.get(a, 0) <= order.get(b, 0) else b


def _count(items) -> dict:
    out: dict[str, int] = {}
    for item in items:
        out[str(item)] = out.get(str(item), 0) + 1
    return dict(sorted(out.items()))


METRIC_UNITS = ("%", "wt%", "at%", "ppm", "ppb", "bleu", "bleu-4", "f1", "accuracy", "precision",
                "recall", "rmse", "mae", "auc", "map", "perplexity", "nm", "um", "µm", "mm", "mpa",
                "kpa", "bar", "k", "c", "h", "ev")


def _metric_pairs(text: str) -> list[tuple[float, str]]:
    """(value, unit) pairs: the numbers a reader would compare between papers."""
    import re
    out: list[tuple[float, str]] = []
    pattern = re.compile(r"(?<![\w.\-])(\d+(?:\.\d+)?)\s*(%|wt%|at%|ppm|ppb|BLEU-?4|BLEU|F1|accuracy|"
                         r"precision|recall|RMSE|MAE|AUC|mAP|perplexity|nm|µm|um|mm|MPa|kPa|bar|eV|K|°C|C)(?![A-Za-z])",
                         re.I)
    for m in pattern.finditer(text):
        try:
            out.append((float(m.group(1)), m.group(2).lower()))
        except ValueError:
            continue
    return out[:4]


def _numbers(text: str) -> list[float]:
    import re
    out = []
    for m in re.finditer(r"(?<![\w.\-])-?\d+(?:\.\d+)?(?![\w\-])", text):
        try:
            out.append(float(m.group(0)))
        except ValueError:
            pass
    return out[:4]


def export(graph: dict, out_dir: Path, graphml: bool = True) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "graph.json", graph)

    # JSON-LD
    context = {
        "@vocab": "https://w3id.org/lkg#", "label": "skos:prefLabel",
        "type": "@type", "head": {"@type": "@id"}, "tail": {"@type": "@id"},
        "evidence": {"@id": "prov:wasDerivedFrom"},
    }
    jsonld = {"@context": context, "@graph": []}
    for node in graph["nodes"]:
        jsonld["@graph"].append({"@id": node["id"], "@type": node["type"], "label": node["label"],
                                 "aliases": node["aliases"], "source_ids": node["source_ids"]})
    for edge in graph["edges"]:
        jsonld["@graph"].append({"@id": edge["id"], "@type": edge["type"],
                                 "head": edge["head"], "tail": edge["tail"],
                                 "evidence": [f"{e['pid']}@{e['start']}-{e['end']}" for e in edge["evidence"]]})
    write_json(out / "graph-jsonld.json", jsonld)

    with open(out / "nodes.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["node_id", "type", "label", "aliases", "source_ids", "n_evidence",
                    "confidence", "cross_paper"])
        for n in graph["nodes"]:
            w.writerow([n["id"], n["type"], n["label"], "|".join(n["aliases"]),
                        "|".join(n["source_ids"]), len(n["evidence"]), n["confidence"],
                        n["cross_paper"]])
    with open(out / "edges.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["edge_id", "type", "head", "head_label", "tail", "tail_label",
                    "source_ids", "evidence_type", "n_evidence", "quote", "pid"])
        labels = {n["id"]: n["label"] for n in graph["nodes"]}
        for e in graph["edges"]:
            ev = e["evidence"][0] if e["evidence"] else {}
            w.writerow([e["id"], e["type"], e["head"], labels.get(e["head"], ""),
                        e["tail"], labels.get(e["tail"], ""), "|".join(e["source_ids"]),
                        e["evidence_type"], len(e["evidence"]), ev.get("quote", ""), ev.get("pid", "")])

    if graphml:
        (out / "graph.graphml").write_text(_graphml(graph), encoding="utf-8")
    files = {"graph.json": "canonical graph", "graph-jsonld.json": "JSON-LD export (json extension so every shipped resource is a supported type)",
             "nodes.csv": "node table", "edges.csv": "edge table"}
    if graphml:
        files["graph.graphml"] = "GraphML"
    return files


def _graphml(graph: dict) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
             '  <key id="label" for="node" attr.name="label" attr.type="string"/>',
             '  <key id="ntype" for="node" attr.name="type" attr.type="string"/>',
             '  <key id="etype" for="edge" attr.name="type" attr.type="string"/>',
             '  <graph id="lkg" edgedefault="directed">']
    labels = {n["id"]: n["label"] for n in graph["nodes"]}
    for n in graph["nodes"]:
        lines.append(f'    <node id="{escape(n["id"])}">'
                     f'<data key="label">{escape(n["label"])}</data>'
                     f'<data key="ntype">{escape(n["type"])}</data></node>')
    for e in graph["edges"]:
        lines.append(f'    <edge id="{escape(e["id"])}" source="{escape(e["head"])}" '
                     f'target="{escape(e["tail"])}"><data key="etype">{escape(e["type"])}</data></edge>')
    lines += ["  </graph>", "</graphml>"]
    return "\n".join(lines) + "\n"


def load_claims(path: Path) -> dict:
    return read_json(path)
