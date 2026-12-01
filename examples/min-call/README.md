# Example case — two synthetic papers

This directory is a **worked example of the input/output interface**, not a platform case.
The two papers, their DOIs, numbers and authors are invented so the example can be
redistributed; nothing here is a real measurement.

Layout mirrors what a platform case ships:

| file | role |
|---|---|
| `case.json` | case id, task text, `output_contract` (the fields the result must carry) |
| `task.md` | the human-readable question |
| `corpus-manifest.json` | one entry per paper: DOI, title, authors, year, licence, hash |
| `material.json` | aggregate paragraph index across both papers |
| `primary-material.json` | paper 1, sections and paragraphs with JATS paragraph ids |
| `secondary-material.json` | paper 2, same shape |
| `claims.json` | what the agent authored after reading: entities, relations, merges |

The parser also accepts the JATS XML the organiser may ship (`secondary-publisher.xml`);
`scripts/selftest.py` builds one in a temporary directory and checks that ingest reads it,
so the XML path is exercised without shipping an `.xml` file in the skill package.

Run it:

```bash
python scripts/cli.py run --input examples/min-call --out work/example-out
```

The expected shape of the result is `templates/result.schema.json`; the graph itself is
`work/example-out/graph.json` and the rendered figures are under `work/example-out/figures/`.
