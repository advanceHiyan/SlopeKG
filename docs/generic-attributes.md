# Slope fields, adoption and change history

See the [library walkthrough](slope-library.md) for the user flow. Saving a recognition result preserves a source. Only an explicit adoption writes recognized values into a slope dossier.

## One field definition

`config/slope-fields.json` defines 105 leaf fields. Six identify the slope, 96 describe it and three register references. A blank field has no stored value. Repeated items can contribute multiple values to one field.

- `GET /api/attribute-dictionary` returns `schema_version` and `compiled_contract`. Use `compiled_contract.fields` in order. The full code identifies the field. A label, similar number or compatible unit cannot identify it.
- `POST /api/settings/attribute-descriptions` accepts `field_code`, `revision`, `actor` and `description`. The current instructions are shared by the form and subsequent recognition tasks. An edit leaves types, allowed units, options, dependencies and validation rules unchanged. The recognition prompt excludes the edit log.
- The definitions are projected into `attribute_fields`. The per-workspace edits in `field_descriptions` supply the latest wording. Each record carries its field definition hash so a wording edit alone leaves adopted values intact.

## Review one or more sources

A snapshot belongs to one source document in a recognition run. Each binding points to a single snapshot through its object record. Reopening the same saved result reuses it. A later run can cite the same PDF bytes while retaining its own objects and evidence. Clients should identify the snapshot explicitly.

Use `POST /api/slope-library/form` for both new and existing slopes.

1. Send `operation=preview` with either `snapshot_id` or `run_id` and `route`. A run may also specify `document_id`. Previewing a run can save its sources. Pass `slope_id` to compare against a specified dossier. If prompted, choose an offered target per group and give a reason in `targets`. Request the preview again.
2. Review the target and each row. A writable value requires an explicit field, an identified slope, appropriate scope, valid typed content and verifiable source references. The server keeps background material (`@source`) and unfilled items such as dictionary gaps (`@gap`) separate from the choices.
3. Send `operation=adopt` with the same scope and targets, the returned `version`, an `operation_id`, `actor`, `confirmed=true` and `groups`. Each group contains only `id` and `accept`, a list of offered row or choice IDs. Choose at most one value per cell. Submit an identity-only choice only when offered.
4. The server rebuilds the preview in the write transaction. It commits the chosen slopes, source associations, values and receipt together. Retry an uncertain submission with its identical body and operation ID. On a stale preview, refresh and review the new choices.

A cell is keyed within a slope by field, repeat item, part, observation period, stage, scenario, role, method or mode, symbol and statistic. Report date belongs to provenance. Equivalent quantities can share a cell across units. Approximation, inequalities and intervals affect value comparison. An equal value with a new citation keeps the primary source and adds supporting evidence. Replacement retains the record ID and uses the newly selected source. Unselected and unmatched old values remain unchanged.

## Other writes

| Entry | Contract |
| --- | --- |
| Slope identity | `/api/slope-library/identity` creates or edits the name, scoped external ID, route, stations and side. Identity fields cannot be duplicated as attribute rows. |
| Manual attribute | Read `GET /api/slope-library/attributes?slope_id=…`. POST `operation=save_adopted` to the same endpoint with slope ID, view version, full field code, raw value, unit, item key, scope, source, actor, reason and confirmation. Editing also requires `record_id` and the exact `record_revision`. The server derives the normalized value and rejects client-supplied candidate links. |
| Site report | POST the current version, observer, observation date, part and description to `/api/slope-library/field-notes?slope_id=…`. This produces a pending observation under `remarks`. Only a pending report can receive `operation=handle_report` on the attributes endpoint with a confirmed `adopt` or `reject` decision. The original report survives later edits. |

`document_excerpt` cites an archived source, physical pages and quotes. `field_observation` records who observed what and when. `manual` requires a stated basis. `reference_registration` records a figure or URI for lookup only.

## Current rows and frozen assessments

In `output/demo/slope-library/dossiers.sqlite3`, `slopes` holds the current identity. `slope_identity_events` logs changed fields. Renaming advances the edit revision while a change of location or identification scope also advances `scope_revision`.

`attribute_records` stores one current row per attribute cell with separate columns for raw and normalized values, unit, scope, source, recorder, reason and decision. Form adoption and manual writes share validation and the same journal. `attribute_changes` stores actual before/after differences with the operator, time, reason and previous decision. Appending a source can advance the revision without changing the value. The revision guards concurrent edits.

`adopted_evidence` exports only admissible adopted attributes. Each record contributes one evidence ID across all supporting citations. Assessment checks the object, period, scenario and evidence required by the rule. A manual basis cannot stand in for an observation or required original document. Previous assessments retain their actual inputs. Changes to relevant values, primary evidence, scope, applicable rules or missing inputs can prompt review. Adding another citation to an unchanged value alone does not invalidate the earlier result.
