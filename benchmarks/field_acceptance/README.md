# Four-arm field acceptance v0.1 (feature freeze)

For the engineering pilot, use protocol version 2. Assign arm A to model
alone, N to model + shared review instructions + native CAD, E to model +
the same instructions + custom engine, and C to both tools. Use the same
common rendering, task, model, tool budgets and metadata across arms.
Freeze the separate reference list with `score.digest(reference)` and store
its digest as `protocol.reference_sha256`. Record `locator_reproduced` as an
independent true/false adjudication per prediction. Supply the engine commit
from the independent freeze record with `--expected-engine <commit SHA>`.
See [engineering release gates](../../docs/project-pilot.md).

The historical v1 protocol below remains available for reproducing its
original experiment. A run with missing reference review is an execution
check, with no ground-truth metrics.

Frozen engine commit: 9179417b2284a1f715b377164eb7242bb9d0b101.
This evaluation-only increment does not modify production checkers, Skill or MCP.
All project materials, answer keys, submissions and results must stay outside
the public repository (or under ignored local-field-evaluation/; never force-add).

## Procedure

1. Choose a development regression drawing set and at least one unseen,
   authorized held-out set. Prior cases that influenced development are not
   blind holdouts. Keep drawing revision and shared task/input manifest fixed.
   Provide common renderings/PDF to all groups; C/D additionally get read-only
   native CAD queries for exactly those drawings, not additional project facts.
2. Before runs, independent reviewers create reference issue groups, anchored
   to exact objects and properties; verify evidence/standard applicability.
   Keep unresolved and rejected opinions distinct. Predeclare the reviewed
   scope and common time budget. Record model/version, settings, input manifest
   and common task hash. Use fresh sessions without historical answers.
3. A model alone; B model+Skill; C B+native CAD MCP; D C+frozen review engine.
   No answer key, prior outputs or cross-arm discussion before all submissions
   are locked. A/B must not use the review engine or CAD MCP. C must not call
   the custom engine. Log tool calls, time, failures, and token/cost data locally.
   Identical model and input visibility except the assigned capabilities.
4. Require atomic issue groups: same object, property and defect. Keep
   independent floors/instances separate. Each arm submits prediction ID,
   finding text, locator and whether it cited a rule. Freeze the predictions
   using score.digest(), store raw submissions read-only, independently record
   their digests and timestamp before adjudication.
5. Blind the adjudicator to arm identities. Verify each finding against actual
   drawing and authoritative sources; assign reference_match, novel_confirmed,
   false, or unresolved. Confirm novel findings separately; do not change the
   predeclared reference denominator. Record evidence and citation correctness
   for every finding. Duplicates count as extra emitted findings, not new hits.
   Track human review time using same measurement procedure. Reconcile
   disagreements with a second reviewer. The scorer cannot certify this custody.
6. Score locally: python benchmarks/field_acceptance/score.py /private/bundle.json
   --output /private/report.json. No upload. JSON contract is demonstrated by
   tests/test_field_acceptance.py fixture(); score.py validates group settings,
   prediction digests, complete adjudication and frozen commit. A successful
   scoring exit is not a release approval.

Metrics: recall relative only to confirmed reference; new independently
confirmed findings reported separately; verified unique yield includes
duplicates, false findings and unresolved claims in denominator; adjudicated
unique precision excludes unresolved but penalizes duplicates; upper bound
assumes every unresolved prediction becomes unique confirmed (not a prediction).
Citation measures do not assume citation identity alone is applicability.
No predictions -> undefined precision, not 100%. No reference -> undefined
recall. Reference incompleteness prevents claims of real project recall.
Pairwise deltas show newly found/lost reference IDs, false and unresolved
counts, elapsed time and reviewer effort. No automatic pass.

## Release decision (proposed, confirm before holdout)

Do not set numeric targets after seeing held-out results. Compare on several
unseen drawings, not just one. D vs C must demonstrate useful gains in confirmed
findings or reviewer time, without losing confirmed critical findings, increasing
unsafe confident conclusions, or deteriorating citation validity. Judge the
severity and evidence separately; no single aggregate score hides safety risks.
If there is no measurable incremental gain, remove or simplify redundant engine
features rather than expand them. Real drawing runs are local; CI only validates
the scorer with synthetic fixtures.
