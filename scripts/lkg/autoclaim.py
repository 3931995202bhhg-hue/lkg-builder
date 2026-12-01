"""Conservative candidate extraction — the floor, not the ceiling.

When a run has no authored claims (no budget, or the agent stalled), this proposes
the few triples that can be read off pattern alone and marks them ``confidence: low``.
It never invents an entity: every candidate carries the sentence it came from, and
``build`` still has to verify that sentence at a paragraph offset.
"""
from __future__ import annotations

import re

from .common import norm, short

SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[])")
METRIC = re.compile(r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>%|BLEU|F1|BLEU-?4|accuracy|precision|recall|"
                    r"RMSE|MAE|R2|AUC|F1-score|perplexity|mAP)", re.I)
COMPARE_VERB = re.compile(r"\b(outperforms?|outperformed|is better than|beats?|improves on|surpasses?)\b",
                          re.I)
_STOP = {"the", "a", "an", "and", "or", "but", "also", "then", "this", "these", "those", "of",
         "on", "in", "at", "for", "with", "by", "to", "than", "which", "while", "whereas"}


def _last_phrase(text: str, max_tokens: int = 4) -> str:
    words = re.findall(r"[A-Za-z0-9][\w\-.%]*", text.strip(" ,;:.()"))
    while words and words[-1].lower() in _STOP:
        words.pop()
    head = words[-max_tokens:]
    return " ".join(head)


def _first_phrase(text: str, max_tokens: int = 5) -> str:
    words = re.findall(r"[A-Za-z0-9][\w\-.%]*", text.strip(" ,;:.()"))
    out = []
    for w in words[:max_tokens]:
        if w.lower() in _STOP and not out:
            continue
        out.append(w)
        if w.lower() in {"and", "which", "that"}:
            break
    while out and out[-1].lower() in _STOP:
        out.pop()
    return " ".join(out)
ON_DATA = re.compile(r"\bon\s+(?:the\s+)?(?P<data>[A-Z][\w\-]*(?:\s+[\w\-]{1,6}){1,5}?"
                     r"(?:dataset|benchmark|test set|corpus|task))", re.I)
NAMED_METHOD = re.compile(r"\b(?:we|this paper)\s+(?:propose|present|introduce|describe)\s+"
                          r"(?P<name>[A-Z][\w\-]+)")


def sentences(text: str) -> list[tuple[int, str]]:
    out, cur = [], 0
    for piece in SENT_SPLIT.split(text):
        piece = piece.strip()
        if piece:
            start = text.find(piece, cur)
            if start < 0:
                start = cur
            out.append((start, piece))
            cur = start + len(piece)
    return out


def _leading_phrase(text: str, max_tokens: int = 2) -> str:
    """The subject a sentence opens with, used when the pre-verb window is a measurement."""
    words = re.findall(r"[A-Za-z0-9][\w\-.%]*", text.strip(" ,;:.()"))
    out = []
    for w in words[:max_tokens + 1]:
        if w.lower() in _STOP and not out:
            continue
        out.append(w)
        if len(out) >= max_tokens:
            break
    return " ".join(out)


def _plausible_name(phrase: str) -> bool:
    """Reject phrases that are obviously a measurement, not an object name."""
    words = phrase.split()
    if not 1 <= len(words) <= 3:
        return False
    if re.search(r"\d\s*(%|ppm|ppb|bar|mpa|kpa|nm|um|µm|mm|h|k|c)\b", phrase, re.I):
        return False
    return True


def propose(corpus: dict, max_per_paper: int = 14) -> dict:
    entities: dict[str, dict] = {}
    relations: list[dict] = []
    merges: list[dict] = []
    seen_edges: set[tuple] = set()

    def entity(label: str, etype: str, pid: str, quote: str) -> str:
        key = norm(label).lower()
        eid = "E" + str(len(entities) + 1).zfill(2)
        if key in entities:
            existing = entities[key]
            if existing["pid"] != pid:
                existing["extra"].append({"pid": pid, "quote": quote})
            return existing["eid"]
        entities[key] = {"eid": eid, "label": norm(label), "type": etype, "pid": pid,
                         "quote": quote, "extra": [], "aliases": []}
        return eid

    for paper in corpus["papers"]:
        paragraphs = [p for p in corpus["paragraphs"] if p["source_id"] == paper["source_id"]]
        per_paper = 0
        for para in paragraphs:
            for start, sent in sentences(para["text"]):
                if per_paper >= max_per_paper:
                    break
                cmp_match = COMPARE_VERB.search(sent)
                if cmp_match:
                    head_label = _last_phrase(sent[:cmp_match.start()])
                    if not _plausible_name(head_label):
                        head_label = _leading_phrase(sent)
                    tail_label = _first_phrase(sent[cmp_match.end():])
                    if head_label and tail_label and head_label.lower() != tail_label.lower() \
                            and _plausible_name(head_label) and _plausible_name(tail_label):
                        head = entity(head_label, "method", para["pid"], sent)
                        tail = entity(tail_label, "method", para["pid"], sent)
                        if head != tail and ("outperforms", head, tail) not in seen_edges:
                            seen_edges.add(("outperforms", head, tail))
                            relations.append({"rid": f"R{len(relations) + 1:02d}", "type": "outperforms",
                                              "head": head, "tail": tail,
                                              "evidence": [{"pid": para["pid"], "quote": sent}],
                                              "conditions": [], "evidence_type": "direct",
                                              "confidence": "low"})
                            per_paper += 1
                metric = METRIC.search(sent)
                if metric:
                    # use the matched text itself as the label, so the label is guaranteed
                    # to occur verbatim in the sentence it cites
                    name = metric.group(0).strip()
                    mid = entity(name, "metric", para["pid"], sent)
                    subject = None
                    m2 = re.match(r"([A-Z][\w\-]*(?:\s+[\w\-]{2,}){0,3})", sent)
                    if m2:
                        subject = entity(m2.group(1), "method", para["pid"], sent)
                    if subject and mid and ("reports", subject, mid) not in seen_edges:
                        seen_edges.add(("reports", subject, mid))
                        relations.append({"rid": f"R{len(relations) + 1:02d}", "type": "reports",
                                          "head": subject, "tail": mid,
                                          "evidence": [{"pid": para["pid"], "quote": sent}],
                                          "conditions": [], "evidence_type": "direct",
                                          "confidence": "low"})
                        per_paper += 1
                data_match = ON_DATA.search(sent)
                if data_match:
                    dname = data_match.group("data")
                    did = entity(dname, "dataset", para["pid"], sent)
                    m3 = re.match(r"([A-Z][\w\-]*(?:\s+[\w\-]{2,}){0,3})", sent)
                    if m3:
                        sub = entity(m3.group(1), "method", para["pid"], sent)
                        if ("evaluated_on", sub, did) not in seen_edges:
                            seen_edges.add(("evaluated_on", sub, did))
                            relations.append({"rid": f"R{len(relations) + 1:02d}",
                                              "type": "evaluated_on", "head": sub, "tail": did,
                                              "evidence": [{"pid": para["pid"], "quote": sent}],
                                              "conditions": [], "evidence_type": "direct",
                                              "confidence": "low"})
                            per_paper += 1

    out_entities = []
    for key, ent in entities.items():
        evidence = [{"pid": ent["pid"], "quote": ent["quote"]}]
        evidence += ent["extra"]
        out_entities.append({"eid": ent["eid"], "label": ent["label"], "type": ent["type"],
                             "aliases": ent["aliases"], "evidence": evidence,
                             "confidence": "low"})
    # same label in both papers is a merge candidate; the quote that names it is the basis
    by_label: dict[str, list[dict]] = {}
    for ent in out_entities:
        by_label.setdefault(norm(ent["label"]).lower(), []).append(ent)
    for label, group in by_label.items():
        if len(group) < 2 or len({e["evidence"][0]["pid"] for e in group}) < 2:
            continue
        merges.append({"canonical": group[0]["eid"], "merged": [e["eid"] for e in group[1:]],
                       "basis": f"identical surface form '{label}' appears in both papers; "
                                f"no distinguishing qualifier found in the matched sentences",
                       "evidence": [{"pid": group[0]["evidence"][0]["pid"],
                                     "quote": group[0]["evidence"][0]["quote"]}],
                       "confidence": "low"})

    return {"paper": {}, "task": {}, "entities": out_entities, "relations": relations,
            "merges": merges, "non_merges": [],
            "note": "auto-proposed candidates: low confidence, pattern-only; replace with authored "
                    "claims before relying on the graph"}
