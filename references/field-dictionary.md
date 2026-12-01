# Field dictionary

Every field below appears in `result.json`. Names are stable; a downstream program may
rely on them.

## Top level

| field | type | meaning |
|---|---|---|
| `case_id` | string | echoed from `case.json` (or the input directory name if the case has none) |
| `skill` | object | name, version, entrypoint, normalisation version used for offsets |
| `status` | enum | `success` · `partial` · `unable` · `refused` — `status_reasons` always explains it |
| `status_reasons` | string[] | every reason the status is not `success`, and every dropped deliverable |
| `task` | string | the case question, echoed |
| `graph` | object | counts, per-type/per-relation histogram, export file names |
| `coverage` | object | `paragraphs_total`, `paragraphs_cited`, `paragraph_coverage`, and per paper `{paragraphs, nodes, edges}` — the completeness numbers a reviewer checks first |
| `entities` | object[] | nodes (see below) |
| `relations` | object[] | edges (see below) |
| `queries` | object | `{queries: [...], counts: {...}}` — every executed query |
| `answers` | object[] | the same queries flattened into answer + evidence, for the contract |
| `merges` | object[] | each alias merge with its quoted basis |
| `non_merges` | object[] | look-alike objects that were kept apart, with the reason |
| `conflicts` | object[] | same subject, different numbers, kept unresolved |
| `sources` | object[] | per paper: `source_id`, DOI, title, authors, year, licence, sha256, paragraph count |
| `uncertainty` | string[] | what the corpus does not support |
| `limits` | string[] | scope limits of the run |
| `validation` | object | `{counts: {errors, warnings}, problems: [...]}` |
| `run` | object | input hashes, paragraph/paper counts, wall time, timestamps |
| `change_log` | object[] | filled when `--prior` was given (see `incremental-update.md`) |
| `figures` | string[] | rendered PNGs |
| `output_contract` | object | the contract declared by the case, echoed verbatim |
| `contract_values` | object | one value per declared key: the graph value, or a pointer object |
| `contract_unmapped` | string[] | declared keys with no direct graph field (a pointer is given) |

`status` is `success` when: paragraphs exist, at least one node passed verification, there
are no error-level problems, and at least three queries returned a result. Anything less is
`partial` (with reasons) or `unable` (no paragraphs / no verified node).

## Entity (node)

| field | meaning |
|---|---|
| `id` | `node:<type>:<hash>` — content-addressed over (type, normalised label), so it is stable across runs and across an incremental update |
| `type` | one of the nine controlled types (`researcher`, `method`, `material`, `task`, `dataset`, `metric`, `result`, `tool`, `concept`) |
| `label` | the paper's own wording, shortest form that identifies the object |
| `aliases` | other denominations merged into this node (each backed by a `merges[]` entry) |
| `source_ids` | which papers attest this node (`P1`, `P2`, …) |
| `cross_paper` | true when more than one paper attests the node |
| `confidence` | `high` · `medium` · `low` — the weakest of the merged members' claims |
| `value`, `unit` | only for `metric` nodes whose numeric value the paper reports |
| `evidence` | spans: `{pid, section, quote, start, end}` — `start`/`end` are offsets in the normalised paragraph text |

`node.id` deliberately does **not** include the paper: one object attested by two papers
is one node with two evidence spans. A node that only one paper attests is not a
cross-paper fact, and `single_source` says so.

## Relation (edge)

| field | meaning |
|---|---|
| `id` | `edge:<hash>` over (type, head, tail) |
| `type` | one of the thirteen controlled relations |
| `head`, `tail` | node ids; direction is part of the meaning (`outperforms` points better → worse) |
| `label` | `"<head label> <type> <tail label>"` for display |
| `source_ids` | papers whose evidence supports this edge |
| `evidence_type` | `direct` (the sentence states it) · `inference` (you derived it; reported separately) |
| `conditions` | free-text qualifiers copied from the text: dataset, feed concentration, temperature, sample |
| `evidence` | spans as above |

## Evidence span

```json
{"pid": "P2#sec2-p2", "paragraph_id": "sec2-p2", "section": "Results",
 "source_id": "P2", "quote": "the graphene oxide membrane used in this study (GO-2, 12 nm flakes) retained 88.4% of Na+",
 "start": 0, "end": 131}
```

`pid` is `<source_id>#<organiser paragraph id>`. `quote` is normalised text; `start`/`end`
index the same normalised string, which `source.json`-equivalent text is reproducible from
the same input (see `normalisation` in `skill`).

## Query result

```json
{"qid": "Q2", "kind": "relation", "question": "...", "status": "success",
 "answer": "3 edge(s) of type 'outperforms'",
 "matched_nodes": [...], "matched_edges": [...],
 "evidence": [{...}], "unresolved": []}
```

`status` is `success` or `no_result`. `no_result` includes the reason; it is never silently
an empty list.

## Normalisation (fixed, versioned)

`nfkc+ws-collapse@1`: NFKC, ligatures folded, curly quotes and dashes unified, soft
hyphens removed, runs of whitespace collapsed to one space, ends trimmed. Offsets refer to
this string — never hand-edit a corpus after ingest, re-ingest instead.
