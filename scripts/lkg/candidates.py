"""Candidate extraction: a broad first draft the agent prunes, not a finished graph.

The point is coverage. A run with 60 minutes of model budget can read a corpus
paragraph by paragraph; a run with 900 seconds cannot. This walks **every** paragraph,
proposes the relations the text states in a pattern it can recognise, and marks all of
it ``confidence: low`` — the agent keeps what it can defend, repairs the quotes with
`check`, and adds the judgement calls the patterns miss.

Nothing here invents text: every proposal carries the sentence it came from and the
paragraph id, so `build` still has to find that sentence at an offset.
"""
from __future__ import annotations

import re
from collections import defaultdict

from .common import norm

SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[])")
METRIC = re.compile(r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>%|wt%|at%|ppm|ppb|BLEU-?4|BLEU|F1|accuracy|"
                    r"precision|recall|RMSE|MAE|R2|AUC|F1-score|perplexity|mAP|nm|µm|um|mm|MPa|kPa|bar|eV|K|°C)",
                    re.I)
COMPARE_VERB = re.compile(r"\b(outperforms?|outperformed|is better than|beats?|improves on|surpasses?|"
                          r"underperforms?|is worse than)\b", re.I)
MADE_FROM = re.compile(r"\b(?:synthesi[sz]ed|prepared|fabricated|made|obtained|produced|assembled)\s+"
                       r"(?:from|by|via|using)\s+(?P<tail>[^.;]{4,90})", re.I)
ON_DATA = re.compile(r"\bon\s+(?:the\s+)?(?P<data>[A-Z][\w\-]*(?:\s+[\w\-]{1,6}){1,5}?"
                     r"(?:dataset|benchmark|test set|corpus|task|feed))", re.I)
PROPOSE = re.compile(r"\b(?:we|this (?:paper|work|study))\s+(?:propose|present|introduce|report|describe|"
                     r"develop)\s+(?:a|an|the)?\s*(?P<name>[A-Z][\w\-. ]{1,60})")
ABBREV = re.compile(r"(?P<full>[A-Z][\w\-]*(?:\s+[\w\-]+){0,6})\s*\((?P<short>[A-Z][A-Z0-9\-]{1,12})\)")

_STOP = {"the", "a", "an", "and", "or", "but", "also", "then", "this", "these", "those", "of",
         "on", "in", "at", "for", "with", "by", "to", "than", "which", "while", "whereas", "we",
         "our", "their", "its", "is", "are", "was", "were", "be", "been", "has", "have", "had"}

MAX_ENTITIES = 160
MAX_RELATIONS = 160


def sentences(text: str) -> list[tuple[int, str]]:
    out, cur = [], 0
    for piece in SENT_SPLIT.split(text):
        piece = piece.strip()
        if not piece:
            continue
        start = text.find(piece, cur)
        if start < 0:
            start = cur
        out.append((start, piece))
        cur = start + len(piece)
    return out


def _last_phrase(text: str, max_tokens: int = 4) -> str:
    words = re.findall(r"[A-Za-z0-9][\w\-.%]*", text.strip(" ,;:.()"))
    while words and words[-1].lower() in _STOP:
        words.pop()
    return " ".join(words[-max_tokens:])


def _first_phrase(text: str, max_tokens: int = 5) -> str:
    words = re.findall(r"[A-Za-z0-9][\w\-.%]*", text.strip(" ,;:.()"))
    out: list[str] = []
    for w in words[:max_tokens]:
        if w.lower() in _STOP and not out:
            continue
        out.append(w)
        if w.lower() in {"and", "which", "that"}:
            break
    while out and out[-1].lower() in _STOP:
        out.pop()
    return " ".join(out)


VERB_CUT = {"is", "are", "was", "were", "be", "been", "being", "has", "have", "had",
            "can", "may", "will", "would", "shows", "showed", "showing", "reach", "reached",
            "reaches", "achieve", "achieves", "achieved", "combine", "combines", "combined",
            "using", "used", "use", "uses", "report", "reports", "reported", "outperform",
            "outperformed", "outperforms", "synthesised", "synthesized", "prepared", "fabricated",
            "obtained", "produced", "assembled", "employ", "employs", "employed", "consist",
            "consists", "comprise", "comprises", "improve", "improves", "improved", "increase",
            "increased", "decrease", "decreased", "remain", "remains", "contain", "contains",
            "exhibit", "exhibits", "display", "displays", "provide", "provides", "allow",
            "allows", "enable", "enables", "require", "requires", "that", "which", "who",
            "where", "when", "while", "however", "here", "there", "this", "these"}


def _leading_phrase(text: str, max_tokens: int = 2) -> str:
    words = re.findall(r"[A-Za-z0-9][\w\-.%]*", text.strip(" ,;:.()"))
    out: list[str] = []
    for w in words[: max_tokens + 2]:
        if w.lower() in _STOP or w.lower() in VERB_CUT:
            if out:
                break
            continue
        out.append(w)
        if len(out) >= max_tokens:
            break
    return " ".join(out)


def _plausible(phrase: str) -> bool:
    words = phrase.split()
    if not 1 <= len(words) <= 4:
        return False
    if re.search(r"\d\s*(%|ppm|ppb|bar|mpa|kpa|nm|um|µm|mm|h|k|c)\b", phrase, re.I):
        return False
    return len(phrase) >= 3


class Draft:
    def __init__(self) -> None:
        self.entities: dict[str, dict] = {}
        self.relations: list[dict] = []
        self._edge_keys: set[tuple] = set()

    def entity(self, label: str, etype: str, pid: str, quote: str,
               value: float | None = None, unit: str | None = None) -> str | None:
        label = norm(label).strip(" .,;:")
        if not label or len(label) > 80:
            return None
        key = (etype, label.lower())
        if key in self.entities:
            ent = self.entities[key]
            if (pid, quote) not in {(e["pid"], e["quote"]) for e in ent["evidence"]}:
                ent["evidence"].append({"pid": pid, "quote": quote})
            return ent["eid"]
        if len(self.entities) >= MAX_ENTITIES:
            return None
        eid = f"E{len(self.entities) + 1:02d}"
        self.entities[key] = {"eid": eid, "label": label, "type": etype,
                              "aliases": [], "confidence": "low", "value": value, "unit": unit,
                              "evidence": [{"pid": pid, "quote": quote}]}
        return eid

    def relation(self, rtype: str, head: str | None, tail: str | None, pid: str, quote: str,
                 evidence_type: str = "direct") -> None:
        if not head or not tail or head == tail:
            return
        key = (rtype, head, tail)
        if key in self._edge_keys or len(self.relations) >= MAX_RELATIONS:
            return
        self._edge_keys.add(key)
        self.relations.append({"rid": f"R{len(self.relations) + 1:02d}", "type": rtype,
                               "head": head, "tail": tail, "confidence": "low",
                               "evidence_type": evidence_type,
                               "evidence": [{"pid": pid, "quote": quote}],
                               "conditions": []})


def propose(corpus: dict) -> dict:
    draft = Draft()
    prefix_to_eid: dict[str, str] = {}
    prefix_evidence: dict[str, dict] = {}
    read = 0

    for para in corpus["paragraphs"]:
        pid = para["pid"]
        read += 1
        for _, sent in sentences(para["text"]):
            # 1. the object the sentence opens with, when it is a method
            subject = _leading_phrase(sent)
            sub_eid = draft.entity(subject, "method", pid, sent) if _plausible(subject) else None

            # 2. comparisons
            cmp_match = COMPARE_VERB.search(sent)
            if cmp_match:
                head_label = _last_phrase(sent[: cmp_match.start()])
                if not _plausible(head_label):
                    head_label = subject
                tail_label = _first_phrase(sent[cmp_match.end():])
                if _plausible(head_label) and _plausible(tail_label):
                    head = draft.entity(head_label, "method", pid, sent)
                    tail = draft.entity(tail_label, "method", pid, sent)
                    rtype = "underperforms" if "worse" in cmp_match.group(0).lower() or \
                        cmp_match.group(0).lower().startswith("under") else "outperforms"
                    draft.relation(rtype, head, tail, pid, sent)

            # 3. metrics
            metric = METRIC.search(sent)
            if metric:
                name = metric.group(0).strip()
                mid = draft.entity(name, "metric", pid, sent,
                                   value=float(metric.group("value")),
                                   unit=metric.group("unit").lower())
                if sub_eid:
                    draft.relation("reports", sub_eid, mid, pid, sent)

            # 4. datasets / feed conditions
            data_match = ON_DATA.search(sent)
            if data_match and sub_eid:
                did = draft.entity(data_match.group("data"), "dataset", pid, sent)
                draft.relation("evaluated_on", sub_eid, did, pid, sent)

            # 5. made from / uses
            made = MADE_FROM.search(sent)
            if made and sub_eid:
                tail = _first_phrase(made.group("tail"), max_tokens=3)
                if _plausible(tail):
                    tid = draft.entity(tail, "material", pid, sent)
                    draft.relation("uses", sub_eid, tid, pid, sent)

            # 6. the method the paper proposes
            proposed = PROPOSE.search(sent)
            if proposed:
                name = _first_phrase(proposed.group("name"), max_tokens=3)
                if _plausible(name):
                    did = draft.entity(name, "method", pid, sent)
                    if sub_eid and did and did != sub_eid:
                        draft.relation("improves", did, sub_eid, pid, sent, "inference")

            # 7. abbreviations: "covalent organic framework membrane (COF-1)"
            for ab in ABBREV.finditer(sent):
                full, short = ab.group("full"), ab.group("short")
                if not _plausible(full):
                    continue
                eid_full = draft.entity(full, "method", pid, sent)
                eid_short = draft.entity(short, "method", pid, sent)
                if eid_full and eid_short and eid_full != eid_short:
                    prefix_to_eid[short] = eid_full
                    prefix_evidence[short] = {"pid": pid, "quote": sent}

    # alias definitions the text states outright: X (hereafter Y), X (Y), X, also known as Y
    for para in corpus["paragraphs"]:
        pid = para["pid"]
        for _, sent in sentences(para["text"]):
            for m in re.finditer(
                    r"(?P<a>[A-Z][\w\-.]{1,60}?)\s*\(\s*(?:hereafter|henceforth|denoted|called)\s*"
                    r"(?P<b>[A-Z][\w\-.]{1,40})\s*\)", sent):
                a_eid = draft.entity(m.group("a"), "method", pid, sent)
                b_eid = draft.entity(m.group("b"), "method", pid, sent)
                if a_eid and b_eid and a_eid != b_eid:
                    prefix_to_eid[m.group("b")] = a_eid
                    prefix_evidence[m.group("b")] = {"pid": pid, "quote": sent}
            for m in re.finditer(r"(?P<a>[A-Z][\w\-.]{1,60}?)\s*\(\s*(?P<b>[A-Z][A-Z0-9\-]{1,12})\s*\)", sent):
                a_eid = draft.entity(m.group("a"), "method", pid, sent)
                b_eid = draft.entity(m.group("b"), "method", pid, sent)
                if a_eid and b_eid and a_eid != b_eid:
                    prefix_to_eid[m.group("b")] = a_eid
                    prefix_evidence[m.group("b")] = {"pid": pid, "quote": sent}

    # aliases and merges ------------------------------------------------------
    by_label: dict[str, list[dict]] = defaultdict(list)
    for ent in draft.entities.values():
        by_label[norm(ent["label"]).lower()].append(ent)

    merges = []
    for label, group in by_label.items():
        pids = {e["evidence"][0]["pid"] for e in group}
        if len(group) > 1 and len(pids) > 1:
            merges.append({"canonical": group[0]["eid"], "merged": [e["eid"] for e in group[1:]],
                           "basis": f"identical surface form '{label}' is used in more than one paper; "
                                    f"check the passages before keeping this merge",
                           "confidence": "low",
                           "evidence": [group[0]["evidence"][0], group[1]["evidence"][0]]})
    label_of = {e["eid"]: e["label"] for e in draft.entities.values()}
    for short, canonical in prefix_to_eid.items():
        for ent in draft.entities.values():
            if ent["eid"] != canonical and norm(ent["label"]).lower() == norm(short).lower():
                merges.append({"canonical": canonical, "merged": [ent["eid"]],
                               "basis": f"the corpus writes '{short}' as the abbreviation of "
                                        f"'{label_of.get(canonical, canonical)}'",
                               "confidence": "low",
                               "evidence": [prefix_evidence.get(short, ent["evidence"][0])]})

    non_merges = []
    generic: dict[str, list[dict]] = defaultdict(list)
    for ent in draft.entities.values():
        base = re.sub(r"\s*\(.*?\)\s*", " ", ent["label"]).strip().lower()
        generic[base].append(ent)
    for base, group in generic.items():
        if len(group) > 1 and len({g["evidence"][0]["pid"][:2] for g in group}) > 1:
            non_merges.append({"entities": [g["eid"] for g in group],
                               "reason": f"the same generic term '{base}' is used with different "

                                         f"qualifiers in parentheses; check whether the sample, batch or "

                                         f"condition differs before treating them as one object",
                               "evidence": [g["evidence"][0] for g in group][:2]})

    entities = [{"eid": e["eid"], "label": e["label"], "type": e["type"],
                 "aliases": e["aliases"], "confidence": "low",
                 **({"value": e["value"], "unit": e["unit"]} if e["value"] is not None else {}),
                 "evidence": e["evidence"]}
                for e in draft.entities.values()]

    return {
        "task": {},
        "entities": entities,
        "relations": draft.relations,
        "merges": merges,
        "non_merges": non_merges,
        "note": ("candidate draft: every paragraph was scanned, all items are confidence=low. Keep what you "
                 "can defend with the quote, delete the rest, and add the relations the patterns missed. "
                 "Run `check` before `build`."),
        "stats": {"paragraphs_scanned": read, "entities": len(entities),
                  "relations": len(draft.relations), "merge_candidates": len(merges),
                  "non_merge_candidates": len(non_merges)},
    }
