# Field validation remediation (sanitized engineering backlog)

No private drawings, drawing identifiers, project parameters, report text, or
real-project evidence are included in this public change.

First field validation identified Windows stdio checker input inheritance
(SW-01), nested door-marker omission (SW-02), overly broad unsupported
entity scope (SW-03), ambiguous door/corridor semantics (SW-04), conversion
integrity and unit provenance (SW-05), exact clause search fallback (SW-06),
cross-view object matching (SW-07), dirty fixture generation (SW-08), and
unrecognized title-block templates (SW-09).

This commit addresses SW-01 (DEVNULL, separate diagnostics, six-tool stdio
assertions, Windows CI), the retrieval behavior of SW-06 (no invented clause
records), and SW-08 (temporary runtime fixtures and tracked fixture/label
diff gate). The remaining items are not claimed resolved. The original
18 benchmark labels and test assertions remain unchanged except for added
tests. Windows field re-test required on the original checkout and authorized
local samples; a CI success does not establish engineering recall.

Acceptance: actual Linux and Windows CI results, all six MCP tools over stdio
without the external input-pipe workaround, explicit clause identity misses
reported separately, and no generated changes to tracked fixture or label
files. Symlink test may skip on Windows without symlink privilege; report
this explicitly. Never publish the internal report or source project data.

SW-09 first increment: title candidate extraction by layout and nested INSERT, explicit tags and labels, source evidence, independent UNKNOWN handling. Synthetic controls added. Actual field recognition still requires a local rerun and independently annotated frame inventory; no claim that real-world 0/27 is resolved.

SW-02: reuse the existing wall traversal to extract recognized door marker anchors in world coordinates, with full INSERT lineage and unique near-gap witness. Regression cases cover 400 mm nested mirror/rotation/translation, layer inheritance, missing/ambiguous markers, top-level witness, nonplanar marker and unrelated INSERT. Does not change the fixed 18-case benchmark, actual door semantics or SW-03 scope gate. Local field rerun still required.
