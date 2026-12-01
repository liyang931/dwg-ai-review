# Nested CAD geometry normalization

Reference: https://ezdxf.readthedocs.io/en/stable/blocks/insert.html .
Reuse INSERT.matrix44() and LWPOLYLINE.virtual_entities(); no source entities
are exploded or modified. Compose leaf-to-root transforms by applying the
matrix chain in reverse order. Preserve each parent INSERT handle and block
name, the definition leaf handle, segment index, source/effective layer and
world coordinates. A handle by itself is not an instance identity.

Supported domain: model-space straight walls, regular single INSERT, planar
default extrusion, finite nonzero scale and equal magnitude X/Y scale
(including reflection), bounded nesting. Layer 0 inherits its enclosing
INSERT effective layer; explicit leaf layer overrides inheritance. No implicit
unit conversion is performed: modelspace mm and actual stored INSERT scale
are used. Block-unit metadata and designer intention still need review.

Limitations: unsupported reachable INSERT blocks screening even on other
layers; array inserts, nonuniform XY scales, tilted insertions, circular
references, curves, nonzero polyline widths, unsupported wall entities and
non-XY final geometry are rejected, not approximated. Dynamic block
visibility, layer visibility, XCLIP, paper-space viewports, attached attribute
semantics, nested door marker matching, full object identity and real clear
width are not validated. No general claim about completeness. Expansion is
bounded by 16 levels, 100000 visits and 2000 wall segments (current pairwise
algorithm). Budget limits lead to UNKNOWN, not a partial pass. A stable
instance locator is only stable within the same drawing revision.

The frozen 18-scenario benchmark is not relabeled or enlarged this round.
New dedicated regression tests cover nesting, translation, rotation, base
point, scale, repeated instances, inheritance and rejection cases. No claims
about real-project recall improvement until independently tested.

Follow-up audit: reachable INSERT with any XCLIP path and any non-single row/column count now fail closed. Source locator in SVG tooltip includes insertion chain. Disabled clipping paths are conservatively rejected too; no view-dependent clipping is implemented.
