# Calibrated title-block spatial cells (experimental)

This increment handles split label/value TEXT, MTEXT and ATTRIB candidates.
Reuse ezdxf INSERT.matrix44(), actual text placement and Shapely polygon
intersection to isolate frames. No new dependencies or proprietary templates.

A local calibration JSON has drawing_sha256, templates and frames. A template
maps each of 图名, 图号, 比例 to {"label":[xmin,ymin,xmax,ymax],
"value":[xmin,ymin,xmax,ymax]} in normalized frame coordinates [0,1].
Regions must have positive area and may not overlap. Each declared frame has
frame_id, layout, template, origin, x_corner, y_corner. The three points
are actual layout coordinates of the local origin and X/Y corners of a
rectangle; they support rotations and reflections. Frames may not overlap
within the same layout. Template reuse across drawings requires a new local
frame list and the actual input hash. Templates are not approvals.

Example synthetic calibration (replace hash and geometry locally):

```json
{
  "drawing_sha256": "<actual SHA-256 of DXF>",
  "templates": {
    "synthetic": {
      "图名": {"label":[0,0.65,0.3,0.9],"value":[0.35,0.65,0.9,0.9]},
      "图号": {"label":[0,0.35,0.3,0.6],"value":[0.35,0.35,0.9,0.6]},
      "比例": {"label":[0,0.05,0.3,0.3],"value":[0.35,0.05,0.9,0.3]}
    }
  },
  "frames": [
    {"frame_id":"S1","layout":"Model","template":"synthetic",
     "origin":[0,0],"x_corner":[1000,0],"y_corner":[0,1000]}
  ]
}
```

CLI: python scripts/title_cells.py drawing.dxf --calibration local.json --json
MCP: inspect_title_blocks(drawing="drawing.dxf",calibration="local.json").
Both files must be within configured root when using MCP.

The text anchor (not glyph extents) is transformed to layout coordinates
and then to normalized frame coordinates. Require exactly one label matching
the field alias and exactly one parseable value, both inside declared cells.
Never select the closest arbitrary text or resolve duplicate values by order.
Unreferenced block definitions are excluded, attached ATTRIB coordinates
are transformed only by enclosing parent matrices. Two-anchor FIT/ALIGNED
text, arrays, XREF, XCLIP and nonplanar text are not silently approximated.
Output includes handles, INSERT path, source anchors, cell bounds and both
file digests. Hashes are integrity identifiers, not independent verification.
All output is UNKNOWN and exit 2: this is evidence extraction, not a check
of engineering compliance. Count recognized fields only within declared frames;
actual sheet coverage is still unknown. The legacy uncalibrated mode is separate.

Limits: at most 100 frames, 100000 visits and bounded evidence per cell.
Anchor matching does not prove glyph containment; layer/viewport visibility,
dynamic block states, automatic frame discovery, table border recognition,
and arbitrary title layouts are not established. Reasons report unresolved
entities. Local operator must independently verify a sample of frame and cell
locations, labels, values, and revision before using them as evidence.
Calibration templates and engineering files remain local. No private drawing
identifiers or data included here.

Validation: ten synthetic tests including split fields, multi-frame attribution,
ambiguity, rotated nested blocks, attached ATTRIB coordinates and hash binding.
Actual field recognition rate requires a local manually annotated frame set
and false-match/unknown counts; cannot be inferred from synthetic tests.
