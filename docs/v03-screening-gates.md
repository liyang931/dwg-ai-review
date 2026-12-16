# v0.3-dev: screening guard and multiple-reference regression

Non-mm drawings, external references, proxy entities, empty geometry and invalid numeric parameters must not be interpreted as engineering passes. Width checks without any candidate return UNKNOWN. Width and egress expose screening_status (FLAG/NO_FLAG/UNKNOWN) and compliance_status=UNKNOWN, because they do not verify actual clear width, safety exits or complete scope. Legacy passed remains a candidate-only boolean or null. Exit 0 means no candidate flag, not compliance. Non-mm is rejected rather than converted because other modules assume mm.

The sole confirmed historical claim is explicitly bound to both existing rule IDs FIRE-014 and FIRE-015. No new GB rule content or external standard text is added. This is an identity check, not independent rule validation.

Existing test subprocesses use sys.executable instead of hardcoded Unix .venv paths. Ten additional synthetic cases test the fail-closed behavior and multi-reference binding. Remaining limitations: top-level line-based heuristics, skipped narrow candidates outside configured ranges, nested geometry, room boundary semantics, and unverified engineering applicability. Independent defect recall remains unmeasured.
