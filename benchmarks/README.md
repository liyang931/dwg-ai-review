# Synthetic screening benchmark v0.1

18 parameterized, programmatically generated DXFs. The label file is independent
of the checker outputs and includes negative, positive and invalid-input
scenarios. Run from the repository root:
```
python benchmarks/run_synthetic.py --gate --output benchmark-report.json
```
CI additionally compares the same generated fixtures against the pinned
pre-change commit 2c2e9182ed7a27e9ac06970ed62fee59ed5b1502. No checked-in
test labels derive from predictions. This is a public developmental benchmark,
not a blind or independently human-adjudicated engineering dataset.

Metrics are scenario-level candidate detection, NOT object-level recall or
engineering compliance accuracy. FLAG positives count as detected, UNKNOWN on
positives is a miss, and UNKNOWN on negatives is not a true negative.
Invalid-input cases are evaluated separately. Known gaps (unmarked small opening,
polyline walls, narrow parallel-wall corridor) remain in the denominator.
They are explicitly allowed as development limitations only, not waived for a
future release. Crashes, unsafe certification, supported-case regressions
and new baseline regressions fail the gate. All width and egress test limits
are synthetic checker parameters, not validated GB requirements.

Next: independent held-out multi-object fixtures with stable object IDs,
engine-to-object matching, geometry invariance and cross-discipline checks,
then authorized real-project blind review. Do not tune the engine to a held-out
test set or claim these numbers as real CAD recall.
