# Extraction rules

The graph is only as good as the sentences it stands on. These are the rules that
produced the gates, written as instructions for the reading pass.

## 1. Name what the paper names

An entity's `label` should be the shortest string the paper itself uses for the object:
`COF-1`, not "the covalent organic framework membrane reported by Example et al.";
`NaCl rejection`, not "how well salt is rejected". If the paper only ever says "the
membrane", it is not yet an entity — find the sentence that names it or leave it out.

Do **not** import names from your own background knowledge. If the corpus spells a method
`COF1`, the entity is `COF1` and `COF-1` becomes an alias only when a quoted passage
equates them.

## 2. One relation per sentence

A sentence that states three facts is three relations, or one relation plus two entities.
Split at `and` / `but` / `;` that join two independently checkable statements, and at every
change of subject or measured quantity.

> "The COF-1 membrane outperformed the polyamide membrane, which rejected 96.1% of Na+,
> and the graphene oxide membrane (GO-1, 40 nm flakes), which rejected 92.7% of Na+."

This is **two** `outperforms` edges (COF-1 → polyamide; COF-1 → GO-1), each quoted from
the passage, plus optionally two `reports` edges for the 96.1% and 92.7% numbers.

## 3. Direct before inferred

`evidence_type: "direct"` only when the quoted sentence states the relation. If you
computed it (two numbers in adjacent sentences, a comparison implied by a table), it is
`"inference"` and stays marked as such in the graph. The gates warn on inference edges
(`W300`) and on comparative edges whose quote has no comparative wording (`W301`).

Co-mention is never a relation. "COF-1 and GO-1 are both membranes" does not make
`COF-1 compares_with GO-1`.

## 4. Conditions belong on the edge

A number without its condition is not comparable across papers. Put the qualifiers into
`conditions` — dataset, feed concentration, temperature, sample batch, metric variant —
copied from the sentence, not paraphrased:

```json
{"type": "reports", "head": "E01", "tail": "E04",
 "conditions": ["500 ppm NaCl feed", "dead-end cell", "2 bar"]}
```

This is what lets a reviewer see that 99.4% (500 ppm) and 98.9% (1000 ppm) are not the
same measurement, and why the build reports them as a conflict rather than an average.

## 5. Metrics carry their number

A `metric` node has `value` and `unit`, and `E205` checks that the number appears in its
own quote. Two papers reporting the same metric become **one** node with evidence from
both; the different numbers stay in the evidence and surface under `conflicts`.

## 6. Prefer the sentence that contains both endpoints

For a relation, the ideal evidence sentence names both objects. If it names only one, the
other endpoint's own evidence must still show it exists, and the edge should usually be
`inference`.

## 7. Leave the graph sparse rather than wrong

A 10-node graph whose every edge is checkable beats a 40-node graph with co-occurrence
edges. If you cannot quote it, it is not in the graph — and `limits` records that the
coverage is partial.

## 8. Queries are part of the deliverable

At least three, each executed by the build, each returning either a result with evidence or
an explicit `no_result` with a reason. Useful shapes:

- `cross_paper` — what do both papers actually attest? (the honesty check on alignment)
- `relation` with `{"type": "outperforms", "cross_paper_only": true}` — comparisons
- `conflicts` — where do the papers disagree, and under which conditions?
- `single_source` — what must not be presented as a cross-paper fact?
- `neighbors` / `path` — how are two objects connected, and through what evidence?
