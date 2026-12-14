# Generic attributes and change history

The daily entry is `/web/slope-library.html`. Existing graph slopes retain their
permanent identity; new slopes can be created without a PDF. The old manual
overwrite form links to this entry. Its write endpoints return HTTP 410, while
historical reads remain available.

## Creating a slope from one unassigned source

The single-source dialog uses the same preview and confirmation endpoint
as cross-document review. With `create: true` and an empty `slope_id` it checks
the proposed name, location and duplicate decisions before showing attributes.
Every item starts unselected. Editing a value or unit selects it. Only selected,
eligible items enter the new dossier. Explicit `identity_only: true` is required
for an empty selection. The server rechecks location, source membership and
attribute eligibility before committing the dossier and selected values together.

## Reviewing a second source

For an unassigned source and an existing slope, POST to
`/api/slope-library/merge` with operation `preview` to compare the proposed
group with the registered location, adopted attributes and original excerpts.
An unmatched old entry stays in place. A missing match says nothing about
whether the other PDF mentions the fact.

Operation `merge` requires the returned version, signed confirmation and one
permitted decision per incoming candidate. The server rebuilds the preview
inside the write transaction. Association, decisions, attribute changes and
reviews commit together. Supporting evidence retains the current value.
A replacement keeps the attribute ID and prior candidate IDs for tracing
frozen evaluation evidence. The preview lists direct attribute references in
the daily assessment workspace. It never rewrites prior assessments.

## Collection contract

`GET /api/attribute-dictionary` returns the original dictionary and
`compiled_contract`. Leaf codes drive both extraction and manual selection.
Definition/taxonomy status does not prohibit collecting literal wording.
Unknown booleans stay unknown; frequencies and damage descriptions are not
automatically converted into annual rates or risk grades.

File references and URIs are identified by their dictionary data types. They
are registered as references, not engineering facts. Existing archived figures
can be referenced; URI registration does not fetch URLs. Neither is exported
as assessment evidence.

## Saving and editing dossier attributes

Use the [report table](slope-library.md) to check locations, sources and
values before filing. `GET /api/slope-library/batch` previews a report by
`snapshot_id` or a dossier by `slope_id`. POST the selected rows, view
`version`, `actor`, `reason` and `confirmed: true` to the same endpoint.
The selected changes are committed together. Unselected material remains
available in the original report.

For a single edit, read `GET /api/slope-library/attributes?slope_id=...`.
POST `operation: save_adopted` with the slope ID, view `version`, field code,
original value, repeat-item key, source, factual scope, recorder, reason and
`confirmed: true`. Corrections carry `record_id` and the exact
`record_revision` for concurrency control. A single transaction updates
`attribute_records`, logs changed fields with their before and after values in
`attribute_changes` and records the decision in `attribute_reviews`. The archive
keeps the current adopted value and any separate proposal awaiting review.
Each batch shares one operation ID. Existing assessments keep their cited evidence.

Site reports submitted through `/api/slope-library/field-notes` are handled
separately. Only a pending site report can be accepted or declined with
`operation: handle_report` on `/api/slope-library/attributes`.

Source kinds are `document_excerpt` (archived identity/hash/page/quote),
`field_observation` (observer/date/original description), and
`reference_registration` (registrant/date/basis). Their metadata cannot be
interchanged to bypass source validation. Multiple parts, times and repeat
items remain separate. Conflicting effective values in the same scope are
excluded from assessment until resolved.

`adopted_records` is the effective archive projection. `adopted_evidence`
exports only admissible engineering attributes. Archive counts, evidence
selection and source-version validation use this projection. Legacy graph
completeness remains separately labelled historical statistics; it is not a
projection of this store.

## Assessment compatibility

New packets use `slopekg.hybrid-evidence/2`. Observation date, report date,
subject/part and scenario are stored separately. Unknown dates are not replaced
by case-window bounds. Frozen evidence retains its scope at the time of assessment.

Each judgment/condition declares a basis kind and its own supporting and
opposing evidence. Missing evidence has structured identifiers. Critical review
items require explicit item-level opinions before whole-result agreement.
Legacy packets remain readable and immutable; new evidence creates a new case.

Structural validation does not prove semantic entailment. Model explanations
remain visibly unverified and must not be presented as professional sign-off.
Dictionary coverage likewise does not establish extraction accuracy or full
automatic handoff. Partial model runs retain their failure state.

## Verification

Backend tests cover generic fields, repeated items, source identity, unknowns,
conflicts, revisions, restoration, HTTP persistence and frozen assessments.
Browser tests cover entry points, draft preservation, source-kind separation,
item reviews and legacy read-only handling. Real model regressions and manual
browser observations are separate evidence from these mechanism tests; their
private artifacts and any unresolved findings are not committed.
