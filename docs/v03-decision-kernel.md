# v0.3-dev: evidence-aware decision kernel

This adds a model-independent numerical interval evaluator and local CLI. The public examples/tests use synthetic rules, not GB requirements.

- `scripts/review_engine.py`: four-state per-obligation decision, exact decimal inclusive comparisons, reviewed applicability, complete-input and scope gates, quantity/unit/revision binding, candidate-screening adapter, and explicit coverage of planned obligations.
- `scripts/review_cli.py`: JSON batch entry point. A zero exit code means processing succeeded, not project compliance.
- `tests/test_review_engine.py`: 24 synthetic unit and integration cases.

Run: `python -m unittest discover -s tests -p test_review_engine.py -v` and `python scripts/review_cli.py local-review.json`.

The input JSON has `plan` (a list of unique obligation IDs), and `items` (an object keyed by those IDs). Each item is either `{"mode":"screening","payload":{...}}` (legacy checker JSON), or `{"mode":"reviewed_numeric","rule":{...},"fact":{...},"gates":{...}}`. See the synthetic test fixture for the full fields. An omitted obligation remains unexecuted. The engine never declares overall project compliance.

Trust boundary: human approvals, artifact identifiers, SHA-256 strings and reviewed scope are supplied by a local trusted workflow. The engine validates their presence and structure, not the hash of file bytes, signature, authenticity, reviewer identity or the truth of the engineering facts. Never treat arbitrary AI-authored JSON as a trusted approval. No actual GB rule is automatically approved by this change. The module currently supports only inclusive single-threshold numerical rules, with explicitly reviewed applicability and intervals in matching units. Absence and contradiction types are not yet executable. Coverage is relative to the supplied plan, not an independently established full drawing audit or defect recall rate. Real-project validation is still required.
