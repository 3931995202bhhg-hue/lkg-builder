---
name: lkg-builder
description: >
  Build an evidence-bound literature knowledge graph from a multi-paper corpus:
  extract entities (method, material, task, dataset, metric, result, concept,
  researcher) and typed relations, bind every node and edge to a verbatim quote
  located in the organiser's own paragraph id, decide which cross-paper labels may
  and may not be merged, run real queries over the graph, and export it
  (graph.json / JSON-LD / CSV / GraphML) together with a JSON result. Use when a
  task says knowledge graph, entity/relation extraction, alias alignment, cross-paper
  merge, 文献知识图谱, 实体对齐, 关系抽取, 证据绑定, graph query over papers, or asks for
  nodes and edges that can be traced back to a paper. Refuses to emit a node or edge
  whose quote cannot be found character-for-character at the claimed paragraph.
version: 1.0.2
license: MIT
---

# lkg-builder

A compiler for literature graphs. **You** supply judgement: which objects matter, how
they relate, which aliases are the same thing. **The scripts** supply what judgement
cannot be trusted with: that the quoted evidence exists at the paragraph you name, that
the relation type and direction are legal, that a merge is justified by a passage that
actually uses the alias.

The failure mode this skill exists to prevent: a graph whose "evidence" is the whole
paragraph, whose relations are co-occurrence, and whose aliases were merged because the
strings looked similar. Every gate below is mechanical: it either passes on the real text
or tells you exactly what to fix.

## When to use / when not to

Use for: turning a supplied corpus (two or more papers) into nodes and edges that a
reviewer can check; answering questions over those papers with paragraph-level evidence;
aligning names across papers without collapsing distinct samples; exporting a graph a
downstream program can load.

Do not use for: inventing a graph without the source text; reading values off figure
pixels (the corpus has none); treating a co-mention as a relation; merging two materials
that share a generic name but differ in sample, condition or dataset.

## The 7 commands

All commands run from the **skill root** (the directory holding this `SKILL.md`; on the
evaluation platform `/skills/weekly-skill`).

```bash
S=scripts/cli.py
W=/app/work            # scratch; the platform gives you this
O=/app/output          # final results; the platform reads this

# if `python` is not on PATH on this image, use `python3` for every command below

# 1. ingest whatever the case ships (JSON index + per-paper JSON + JATS XML)
python $S ingest --input /input --out $W/corpus.json --case-id "$CASE_ID"

# 2. browse: what paragraphs exist, and what they say
python $S paragraphs --corpus $W/corpus.json --outline          # one line per paragraph
python $S paragraphs --corpus $W/corpus.json --source P1 --limit 5
python $S find --corpus $W/corpus.json --query "outperformed the polyamide membrane"

# 3. bootstrap a broad draft from every paragraph, then prune it (schema below)
python $S candidates --corpus $W/corpus.json --out $W/claims.json

# 4. lint the draft: this is the fast repair loop
python $S check --corpus $W/corpus.json --claims $W/claims.json

# 5. build: verify, build the graph, run the queries, export and render
python $S build --corpus $W/corpus.json --claims $W/claims.json --out $O --case /input/case.json

# 6. one command if you have no budget left: ingest + candidate draft + build
python $S run --input /input --out $O

# 7. after a build: did the result keep up with the contract?
python $S audit --result $O/result.json
```

`candidates` is not a result. It scans **every** paragraph and proposes what a pattern can
see (comparisons, reported numbers, `X synthesised from Y`, datasets, the method the paper
proposes, `Full name (ABBR)`), all at `confidence: low`. Your job is to keep what you can
defend, delete the rest, fix types, and add the relations a pattern cannot see
(`supports`, `contradicts`, `part_of`, `same_as`). Working this way reaches a complete
graph inside the budget; authoring from an empty file does not.

**Completeness bar** — a run that clears these is a submission, not a draft:

| measure | bar |
|---|---|
| verified nodes | ≥ 20 (both papers represented) |
| verified edges | ≥ 15, at least 3 relation types |
| paragraphs cited | ≥ 40 % of `coverage.paragraphs_total` |
| queries executed | ≥ 3, with evidence |
| merge / non-merge decisions | ≥ 1 of each when both papers use similar terms |

`result.json.coverage` reports exactly these numbers; check them before you report `success`.


The ARM manifest points at `src/reproduce.py`, which is the same pipeline with no
arguments (`/input` -> `/app/output`). If a harness runs the entrypoint instead of the
steps above:

```bash
python src/reproduce.py
```

`build` writes `result.json`, `graph.json`, `graph-jsonld.json`, `nodes.csv`, `edges.csv`,
`graph.graphml`, `queries.json`, `validation.json` and `figures/*.png`.

## The one rule

> A node or edge is not a result until its quote is found, character for character, in
> the paragraph named by `pid`.

`check` and `build` re-locate every quote; a near-miss returns `E001` with the closest
real spans and their offsets. Repair from those spans — do not paraphrase and do not
widen the quote until it passes.

## Workflow, and why each step exists

### 1. Ingest once, then never hand-edit

`ingest` discovers records by shape (paragraphs are objects with an id and a text) and
writes `corpus.json`: one entry per paper (`source_id`, DOI, title, authors, year,
licence, hash) and one per paragraph (`pid = "<source_id>#<jats_id>"`, normalised text,
section). It accepts a JSON aggregate index, per-paper JSON and JATS XML in any mix, and
records every guess in `warnings`. **Paragraph ids are the organiser's own ids** — no PDF
page numbers are invented by this skill, and none should be.

If `warnings` says a paper produced no paragraphs, say so in the result instead of
inventing content for it.

### 2. Read before you extract

Spend a few commands, in this order:

```bash
python scripts/cli.py paragraphs --corpus $W/corpus.json --outline
python scripts/cli.py paragraphs --corpus $W/corpus.json --source P2 --grep "reject|flux|ppm"
python scripts/cli.py find --corpus $W/corpus.json --query "<the wording you remember>"
```

You are looking for: the object names a paper **actually uses** (its own spelling), the
sentences that state a relation, and the numbers with their conditions (dataset, feed
concentration, temperature, sample). Never name an entity by what you know from other
papers; name it by what this corpus says.

### 3. Prune the candidate draft into claims.json

Start from `candidates` (every paragraph scanned, everything `confidence: low`) and turn it
into a defence: delete the entities that are not objects (`Membranes`, `the resulting
powder`), retype the ones that are (`material` vs `method`), keep the evidence you can
defend, and add what the patterns cannot see. The schema below is what you edit.

```json
{
  "task": {"question": "..."},
  "entities": [
    {"eid": "E01", "label": "COF-1", "type": "method", "aliases": ["COF1"],
     "confidence": "high",
     "evidence": [{"pid": "P1#abstract-p1", "quote": "…verbatim sentence…"}]},
    {"eid": "E04", "label": "NaCl rejection", "type": "metric",
     "value": 99.4, "unit": "%", "confidence": "high",
     "evidence": [{"pid": "P1#abstract-p1", "quote": "…achieves a NaCl rejection of 99.4%…"}]}
  ],
  "relations": [
    {"rid": "R01", "type": "uses", "head": "E01", "tail": "E02",
     "evidence_type": "direct",
     "evidence": [{"pid": "P1#sec2-p1", "quote": "…synthesised from …"}]}
  ],
  "merges": [
    {"canonical": "E01", "merged": ["E12"],
     "basis": "paper 2 defines COF1 as COF-1",
     "evidence": [{"pid": "P2#abstract-p1", "quote": "We fabricated COF1 (hereafter COF-1) …"}]}
  ],
  "non_merges": [
    {"entities": ["E06", "E07"],
     "reason": "GO-1 (40 nm flakes) vs GO-2 (12 nm flakes): different samples",
     "evidence": [{"pid": "P1#sec2-p3", "quote": "…GO-1, 40 nm flakes…"}]}
  ],
  "queries": [
    {"qid": "Q1", "kind": "cross_paper", "question": "…", "params": {}},
    {"qid": "Q2", "kind": "relation", "question": "…", "params": {"type": "outperforms"}}
  ]
}
```

Rules that the gates enforce:

| Gate | Rule |
|---|---|
| `E001` | the quote is an exact substring of the paragraph text (after fixed normalisation) |
| `E101` | the `pid` exists in the corpus |
| `E201/E300` | the entity type and relation type are in the controlled lists (`references/`) |
| `E204` | the quote shows the entity: the label verbatim, or every number in it plus 80% of its words |
| `E205` | a metric's declared `value` occurs in its own quote |
| `E302` | the relation's type can join those two entity types (direction included) |
| `E401/E402` | a merge quotes a passage that actually uses the alias |
| `W402` | two similar labels of the same type were neither merged nor declared distinct |

Three queries minimum; `cross_paper`, `relation`, `conflicts`, `single_source`,
`neighbors`, `path`, `entity`, `third_party` are available. A query that legitimately has
no answer must say so — that is a result, not a failure.

### 4. Build, read the report, fix, rebuild

`build` prints `STATUS=… nodes=… edges=… cross_paper=… errors=…` and a `self-audit` score.
Aim for `errors=0` and at least one node attested by both papers. Every remaining error
names the id, the paragraph and the repair.

### 5. Say what you could not do

The result carries `uncertainty` and `limits` lists, filled from the corpus warnings, the
single-paper nodes and the conflicts the build kept unresolved. A partial graph with an
honest limit list scores better than a complete-looking graph with invented edges.

## Cross-paper alignment (the part reviewers look at hardest)

- **Merge only with a quoted basis.** "COF1" may be merged into "COF-1" because paper 2
  writes `COF1 (hereafter COF-1)`. Similar spelling is not a basis; `W402` will ask.
- **Do not merge across different samples.** A generic term ("graphene oxide membrane",
  "the catalyst", "the dataset") is not an identity claim. If the two papers used
  different flakes, batches, concentrations or datasets, record a `non_merge` with the
  reason and the evidence.
- **Keep conflicting numbers apart.** The same subject reporting 99.4% in one paper and
  98.9% in another with a different feed concentration is a conflict, not an average.
  `build` records it under `conflicts` with both quotes and both conditions.
- **Direction matters.** `outperforms` points from the better to the worse; `evaluated_on`
  from method to dataset. The vocabulary file states the allowed types for each edge.

## Failure handling

| Situation | Behaviour, and what you should do |
|---|---|
| No text layer / unparsable XML | that file is skipped, `warnings` says so; the rest of the corpus is still built |
| One paper has no paragraphs | result status `partial`; cross-paper claims are dropped, not faked |
| A quote will not match | `E001` prints the closest real spans with offsets; re-quote from them |
| No cross-paper node | `W501`; report the two papers as separate subgraphs rather than forcing a merge |
| No conflict | `conflicts: []` — not every corpus contradicts itself |
| Query has no answer | `status=no_result` with the reason; keep it in the result |
| Figure rendering fails | the result still writes; the reason is appended to `status_reasons` |

## Budget

The platform allows 64 model requests and 900 seconds per case. A split that reaches the
completeness bar: 1 `ingest`, 1 `candidates`, 2–3 `paragraphs`/`find` calls to check the
draft against the text, then 3–4 `check` → `build` passes, then the write-up. Do not spend
the budget reading paragraph by paragraph: `candidates` has already looked at all of them,
and each `build` costs under a second. `run` exists so that a starved run still delivers an
honest, complete-shaped graph instead of nothing.

Details: `references/field-dictionary.md`, `references/relation-vocabulary.json`,
`references/extraction-rules.md`, `references/failures.md`, `references/limits.md`,
`references/incremental-update.md`.
