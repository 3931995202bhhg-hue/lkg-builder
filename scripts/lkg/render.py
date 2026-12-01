"""Figures: the graph, its evidence coverage, and one query's subgraph.

Drawn with Pillow only (the pinned image has no matplotlib), and every label is
the graph's own label — a figure never adds a claim the JSON does not contain.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .common import short

COLORS = {
    "method": (54, 96, 180), "material": (170, 90, 40), "task": (40, 140, 90),
    "dataset": (120, 60, 160), "metric": (190, 60, 90), "result": (200, 130, 20),
    "concept": (90, 90, 90), "researcher": (30, 130, 150), "tool": (140, 120, 30),
}
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10
        return ImageFont.load_default()


def _wrap(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def _canvas(w: int, h: int, title: str, subtitle: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (w, h), (252, 251, 248))
    d = ImageDraw.Draw(img)
    d.text((28, 22), title, font=_font(26), fill=(30, 30, 30))
    d.text((28, 58), subtitle, font=_font(15), fill=(110, 110, 110))
    return img, d


def overview(graph: dict, out: Path) -> Path:
    nodes = graph["nodes"]
    types = [t for t in COLORS if any(n["type"] == t for n in nodes)] or ["concept"]
    col_w, row_h = 330, 62
    tallest = max(1, max(sum(1 for n in nodes if n["type"] == t) for t in types))
    w = max(960, 60 + col_w * len(types))
    h = max(360, 190 + row_h * tallest)
    img, d = _canvas(w, h, "Knowledge graph — nodes by entity type",
                     f"{len(nodes)} nodes, {len(graph['edges'])} edges; "
                     f"quote-backed evidence only")
    pos = {}
    for ci, etype in enumerate(types):
        column = sorted([n for n in nodes if n["type"] == etype], key=lambda n: n["label"])
        for ri, node in enumerate(column):
            x = 60 + ci * col_w + 120
            y = 130 + ri * row_h
            pos[node["id"]] = (x, y)
            d.text((20 + ci * col_w, 100), etype.upper(), font=_font(13), fill=COLORS[etype])

    show_edge_labels = len(graph["edges"]) <= 14
    for edge in graph["edges"]:
        a, b = pos.get(edge["head"]), pos.get(edge["tail"])
        if not a or not b:
            continue
        color = (150, 150, 150) if edge["evidence_type"] == "direct" else (214, 150, 70)
        d.line([a, b], fill=color, width=2 if len(edge["source_ids"]) > 1 else 1)
        if show_edge_labels:
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            d.text(mid, edge["type"], font=_font(10), fill=(120, 120, 120))

    for node in nodes:
        x, y = pos[node["id"]]
        r = 9 if node.get("cross_paper") else 7
        d.ellipse([x - r, y - r, x + r, y + r], fill=COLORS.get(node["type"], (90, 90, 90)),
                  outline=(30, 30, 30) if node.get("cross_paper") else None,
                  width=2 if node.get("cross_paper") else 1)
        d.text((x + r + 8, y - 9), _wrap(node["label"], 30), font=_font(13), fill=(40, 40, 40))
        if node.get("aliases"):
            d.text((x + r + 8, y + 7), "alias: " + _wrap(", ".join(node["aliases"]), 26),
                   font=_font(10), fill=(120, 120, 120))

    d.text((28, h - 34), "double ring = attested in both papers · orange edge = inference, not a direct statement",
           font=_font(13), fill=(110, 110, 110))
    path = out / "overview.png"
    img.save(path)
    return path


def coverage(graph: dict, out: Path) -> Path:
    nodes = sorted(graph["nodes"], key=lambda n: (-len(n["evidence"]), n["label"]))[:18]
    w, h = 1000, 150 + 30 * max(1, len(nodes))
    img, d = _canvas(w, h, "Evidence coverage per node",
                     "spans verified at a paragraph offset; more is not better, but zero would be a bug")
    max_ev = max([len(n["evidence"]) for n in nodes] + [1])
    for i, node in enumerate(nodes):
        y = 110 + i * 30
        d.text((24, y), _wrap(node["label"], 34), font=_font(13), fill=(40, 40, 40))
        width = int(520 * len(node["evidence"]) / max_ev)
        d.rectangle([360, y + 2, 360 + width, y + 16], fill=COLORS.get(node["type"], (90, 90, 90)))
        d.text((890, y), f"{len(node['evidence'])} · {'P1+P2' if node.get('cross_paper') else node['source_ids'][0]}",
               font=_font(12), fill=(90, 90, 90))
    path = out / "coverage.png"
    img.save(path)
    return path


def query_figure(graph: dict, result: dict, out: Path, name: str = "query.png") -> Path:
    nodes = result.get("matched_nodes") or []
    edges = result.get("matched_edges") or []
    w, h = 1100, 640
    img, d = _canvas(w, h, f"Query {result.get('qid')} — {short(result.get('question', ''), 70)}",
                     f"{result.get('status')}: {short(result.get('answer', ''), 110)}")
    if not nodes:
        d.text((40, 140), "no subgraph: " + short(result.get("answer", ""), 140), font=_font(16),
               fill=(150, 60, 60))
        img.save(out / name)
        return out / name
    cx, cy = w / 2, 330
    radius = min(250, 110 + 26 * max(1, len(nodes)))
    ids = [n["id"] for n in nodes]
    pos = {}
    for i, node in enumerate(nodes):
        angle = 2 * math.pi * i / max(1, len(nodes)) - math.pi / 2
        pos[node["id"]] = (cx + radius * math.cos(angle), cy + radius * 0.7 * math.sin(angle))
    labels = {n["id"]: n["label"] for n in nodes}
    for edge in edges:
        a, b = pos.get(edge["head"]), pos.get(edge["tail"])
        if a and b:
            d.line([a, b], fill=(160, 160, 160), width=2)
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            d.text(mid, edge["type"], font=_font(11), fill=(110, 110, 110))
    for node in nodes:
        x, y = pos[node["id"]]
        r = 10 if node.get("cross_paper") else 8
        d.ellipse([x - r, y - r, x + r, y + r], fill=COLORS.get(node["type"], (90, 90, 90)),
                  outline=(30, 30, 30) if node.get("cross_paper") else None, width=2)
        d.text((x + r + 7, y - 8), _wrap(node["label"], 24), font=_font(13), fill=(40, 40, 40))
    evidence = result.get("evidence") or []
    y0 = h - 26 - min(4, len(evidence)) * 34
    d.text((28, y0 - 26), "evidence behind this subgraph", font=_font(13), fill=(90, 90, 90))
    for i, ev in enumerate(evidence[:4]):
        d.text((28, y0 + i * 34),
               _wrap(f"{ev['pid']} [{ev['start']}-{ev['end']}]: {short(ev['quote'], 110)}", 120),
               font=_font(12), fill=(70, 70, 70))
    d.text((28, h - 30), f"{len(nodes)} nodes · {len(edges)} edges · every edge carries a paragraph id",
           font=_font(12), fill=(110, 110, 110))
    img.save(out / name)
    return out / name


def render_all(graph: dict, queries: dict, out: Path) -> list[str]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    made = [overview(graph, out), coverage(graph, out)]
    for result in queries["queries"][:2]:
        made.append(query_figure(graph, result, out, name=f"query-{result['qid'].lower()}.png"))
    return [str(p.relative_to(out.parent)) if p.parent == out else str(p) for p in made]
