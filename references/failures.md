# Failure matrix

Every diagnostic the build can emit, what it means, and the repair. `check` prints the
same codes without writing anything.

## Errors — the node/edge is not in the graph until fixed

| code | message | repair |
|---|---|---|
| `E001` | quote is not a verbatim substring of the paragraph | the diagnostic prints the closest real spans with offsets — copy from one of them |
| `E100` | evidence without paragraph id | add `"pid"` |
| `E101` | paragraph id does not exist in the corpus | `cli.py paragraphs --outline` lists real ids |
| `E200` | duplicate entity id | renumber |
| `E201` | unknown entity type | use one of the nine in `relation-vocabulary.json` |
| `E202` | empty label | name the object |
| `E203` | no verified evidence span | add one; unsupported entities are not allowed to exist |
| `E204` | the quote does not show the object | quote a sentence that names it (label verbatim, or all its numbers + 80% of its words) |
| `E205` | declared metric value absent from the quote | quote the sentence that reports the number |
| `E300` | unknown relation type | use the controlled list |
| `E301` | head/tail reference a missing entity | fix the id |
| `E302` | relation cannot join those entity types | see `allowed` in the vocabulary; e.g. `uses` needs a method head |
| `E303` | no verified evidence span | add the sentence that states the relation |
| `E304` | bad `evidence_type` | `direct` or `inference` |
| `E400` | merge references a missing entity | fix the ids |
| `E401` | merge has no evidence | a merge needs the passage that uses the alias |
| `E402` | the merge quote never uses the alias | quote the sentence that equates the names |
| `E500` | non-merge needs ≥2 existing entities | fix the ids |
| `E501` | non-merge without a reason | state why the objects differ |

## Warnings — legal, but a reviewer will ask

| code | meaning | what to do |
|---|---|---|
| `W300` | relation is an inference | keep it, but it is reported separately from direct statements |
| `W301` | comparative edge without comparative wording | quote the comparison, or mark the edge `inference` |
| `W400` | the merge quote lacks the canonical label | quote both denominations in one passage |
| `W401` | the merge evidence mentions a difference | check the objects really are the same; if not, make it a `non_merge` |
| `W402` | two similar labels of one type are neither merged nor separated | merge with a quoted basis, or record `non_merges` |
| `W500` | a paper contributed no node | either extract from it or say so in `uncertainty` |
| `W501` | no node is attested by both papers | report two subgraphs rather than forcing a merge |

## Runtime failures and their handling

| situation | behaviour |
|---|---|
| JSON unparsable | file skipped, `corpus.warnings` names it, other files still ingested |
| JATS XML malformed | `lxml recover=True` salvages what it can; if no `<p>` survives the file is skipped with a warning |
| no paragraphs at all | `status: unable`, reason recorded, `result.json` still written |
| no claims and no budget | `run` uses `autoclaim`; the result says the claims were auto-proposed and are `confidence: low` |
| figure rendering throws | the result is written first; the reason goes to `status_reasons` |
| a paper has no licence/hash in the manifest | recorded as null in `sources`; the run does not invent one |

## What this skill will not do

- It will not accept a paraphrase as evidence, even a very close one.
- It will not merge two names because they look alike; it asks for the sentence.
- It will not resolve a numeric conflict by picking a value.
- It will not call a self-built page "the PDF page"; paragraph ids are the organiser's.
- It will not invent a value for a figure it cannot read.
