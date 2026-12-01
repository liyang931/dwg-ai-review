# Geometry re-audit after the 148-test green baseline

The old pairwise wall-gap algorithm could flag a gap even when an intervening
collinear segment filled it. Use the existing Shapely STRtree dependency to
shortlist intervening segments and exact-ish projection overlap to reject
non-adjacent gap pairs. Numerical coincidence epsilon=1e-6 mm is NOT an
engineering tolerance; different/nearby wall faces remain ambiguous. This
does not infer doors, wall faces, obstacles or topology from arbitrary CAD.

The old near-parallel corridor measurement used q1 only, making result dependent
on endpoint ordering. Use a canonical reference and minimum projected normal
separation within the common span; crossing pairs are not considered corridors.
The existing candidate range is unchanged; narrow corridors outside that
range remain a known miss, because arbitrary parallel lines can represent a
wall thickness rather than a corridor.

ezdxf's standard block expansion does not apply XCLIP automatically.
Use XClip.has_clipping_path to reject clipped references (including disabled
paths) rather than measuring hidden content. Reject any non-single array count,
even when zero spacing makes mcount report a single position. The SVG selected
segment tooltip now displays full INSERT lineage and leaf handle.

References: https://ezdxf.readthedocs.io/en/stable/tools/xclip.html ,
https://ezdxf.readthedocs.io/en/stable/disassemble.html ,
https://shapely.readthedocs.io/en/stable/strtree.html .

Ten regression tests cover these counterexamples. No changes to GB limits or
18-scenario benchmark labels. Remaining risk: visibility states, XCLIP
implementation, near-collinear ambiguity, CAD unit/semantic identity,
partial overlap/intervening obstacles and real egress path. Full audit not
claimed. Before adding semantic room/door connectivity, verify CI and test
against authorized multi-object drawings.
