# Limits of this skill (and of any single run)

## Scope

- **Coverage is graph-scoped, not corpus-scoped.** The graph contains the objects the run
  chose to read and quote. Paragraphs nobody read stay unread; `limits` in every result
  says so. A reviewer should not read an absent edge as evidence of absence.
- **Claim selection is judgement.** Two careful readers produce different, defensible
  graphs. The skill makes each one checkable; it does not make them identical.
- **Verified evidence is not truth.** A quote that is found at an offset proves the paper
  says it. It does not prove the paper is right, nor that the measurement generalises.
- **No PDF pagination.** Paragraph ids are the organiser's JATS ids. The corpus exposes no
  page numbers, so none are claimed. If a case supplies a PDF, its pages are still not the
  evidence locator — the paragraph id is.
- **Formulas are linearised.** Inline sub/superscripts arrive flattened. Any statement
  that depends on the exact formula is either quoted with the flattened text or marked
  `inference`.
- **No figure pixels, no supplements, no underlying data.** Values that only exist in a
  plot are not read; the skill says so instead of estimating them.
- **Cross-paper identity is only as good as the quoted basis.** A merge is justified by a
  passage that uses the alias; without such a passage the skill keeps the nodes apart.
- **Generic terms are not identities.** "Graphene oxide membrane", "the catalyst", "the
  dataset" may be different objects in different papers. The default is *not* to merge.

## Known weak spots

- Entity typing for borderline objects (is a membrane a `material` or a `method`?) is
  inconsistent across runs; both are defensible and the type is recorded either way.
- `autoclaim` (the no-budget fallback) has low precision: it proposes pattern matches and
  labels them `confidence: low`. It is a floor, not a result.
- Near-duplicate detection (`W402`) uses string similarity; it can flag genuinely distinct
  objects that happen to share a phrase. The repair is a `non_merge` with a reason, which
  is a *better* outcome than the warning.
- Conflict detection compares numbers with units; a conflict that depends on a condition
  ("same metric, different temperature") is only as visible as the `conditions` recorded
  on the edge.

## What "done" means here

A run is done when `result.json` says `status: success` or gives the reason it is
`partial`, every node and edge carries a paragraph id and an exact quote, at least three
queries were executed (or their `no_result` explained), and `uncertainty` includes
everything the corpus could not settle.
