# Incremental update

The platform may run the skill on a case whose corpus grows, or a user may add a third
paper to a graph that already exists. This is how the graph behaves then, and what you
should report.

## Node identity is content-addressed

```
node_id = node:<type>:<16 hex of sha256(type ∥ normalised label)>
```

Consequences:

- A node that means the same thing keeps its id when another paper is added, is re-read, or
  the run is repeated. Nothing needs renumbering.
- A node that changes *only* its aliases keeps its id, because the id uses the canonical
  label.
- Two runs over the same corpus produce identical ids. `scripts/selftest.py` proves it by
  building twice and comparing.

## Adding a paper

```bash
# 1. describe the new paper in the manifest, add its material file, re-ingest
python scripts/cli.py ingest --input /input-with-third-paper --out work/corpus2.json

# 2. keep the previous graph for the diff
cp output/graph.json work/graph-before.json

# 3. re-author or extend claims.json for the new paper, then rebuild against the old graph
python scripts/cli.py build --corpus work/corpus2.json --claims work/claims.json \
        --out output --prior work/graph-before.json
```

`result.json.change_log` then reports:

| entry | meaning |
|---|---|
| `nodes_added` / `nodes_kept` / `nodes_dropped` | by id, with the first 50 ids listed |
| `edges_added` / `edges_kept` / `edges_dropped` | same, for relations |
| `merges_added` | merges that did not exist in the prior graph |
| `id_stability` | how many node ids survived unchanged, and why |

A node is **dropped** only when its evidence no longer exists in the corpus (a re-ingest
that lost a paragraph). That is a data problem, not a modelling choice — check
`corpus.warnings` first.

## What must not change on an update

- An id may not be re-used for a different object. Because ids are derived from the
  normalised label, this can only happen if you rename an object, which produces a new id
  and leaves the old one as an alias — record that as a merge.
- A merge decision may not be reversed silently. If paper 3 shows that two merged nodes
  were different objects, keep the merge record, add a `non_merges` entry explaining the
  split, and say it in `change_log` / `uncertainty`.
- A conflict may not disappear because a new paper agreed with one side. Keep all three
  values with their conditions; the conflict is a property of the corpus.

## Conflict handling on growth

When a third paper reports a third value for the same metric (`99.4 %`, `98.9 %`,
`99.1 %`), the conflict record grows to three values, each with its own `pid`, quote and
`conditions`. The graph keeps one metric node; the disagreement lives in `conflicts`, and
`queries` of kind `conflicts` returns it.

## Reporting an update

`change_log` is part of `result.json`, so a reviewer sees the delta without diffing two
files. `result.json.uncertainty` should name any paper that was added but not yet read.
