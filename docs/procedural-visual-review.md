# Procedural visual review research (2026-12-01)

## Verified public reference material

- https://github.com/cloveric/claude-drawing-skill : procedural rendering, composition script, iterative render/review/fix. README claims 83 styles; not a CAD tool.
- https://claude.com/blog/claude-builds-visuals : official interactive visual output. HTML/SVG are a presentation layer, not a geometry solver.
- https://github.com/cathrynlavery/diagram-design : semantic pattern selection, reference files, geometry/data self-checks; candidate design inspiration.
- https://github.com/jgraph/drawio-mcp : native editable diagram files, MCP Apps and shape retrieval; suitable for system logic diagrams, not a CAD measurement kernel.
- https://github.com/frontsail-ai/aspicio : DXF/vector-PDF viewing, shared parse/render pipeline, structured agent queries, MCP Apps; evaluate actual implementation and license before adoption.
- https://github.com/mlightcad/cad-viewer : local browser CAD view, layers and measurements; candidate for future review UI. Verify licenses of optional converters separately.
- https://ezdxf.readthedocs.io/en/stable/tutorials/image_export.html : existing dependency offers SVGBackend and frontend/backend separation. Its transformed SVG coordinates are NOT the original DXF coordinates.

## X research limitations

- https://x.com/i/trending/2021151545648439757 : indexed X trend summary of draw.io MCP, not individual post evidence; official repo above corroborates the project.
- https://x.com/i/trending/2032432060002890080 : indexed trend about GenCAD parametric command reconstruction; mechanical CAD research, not evidence of construction drawing accuracy.
- https://x.com/Onshape/status/2061440183564709951 : June 1 public post about a CAD-to-simulation multi-agent proof of concept, not a verified construction review system.
- Recent Claude procedural drawing original X posts were not reliably retrieved. Do not infer their engagement or popularity metrics from secondary articles.

## Adoption

The key separation is structured geometry and relations -> deterministic
rendering -> human/agent visual inspection -> verified correction. Pixels
never override the coordinate data or rule engine. A rendered picture alone
cannot prove an engineering fact.

This commit adds scripts/render_width_evidence.py: local CLI reruns the existing
width checker, hashes the input before and after, draws two actual source
segments with uniform scaling and explicit Y flip, records source handles and
full candidate data in SVG metadata. No full-DXF view, no automatically generated
approval, no external network or script in the SVG. Output must be a new .svg
file. Hash checks are not a secure filesystem snapshot or signed evidence.

Example:
python scripts/render_width_evidence.py drawing.dxf evidence.svg --min-width 900 --kind door --index 0

The threshold is supplied by the operator and is not a verified GB requirement.
The card is explicitly a candidate visualization, not a full drawing excerpt
or actual effective width. Visual QA currently tests SVG structure and source
binding, not screenshot appearance. Six synthetic tests added.

Next: evaluate existing CAD viewer SDKs and ezdxf renderer on actual fixtures,
use a single world-coordinate transform for source views and overlays, add
unsupported-entity warnings, reference-image diff and screenshot tests, then
provide opt-in local MCP Apps visualization. No third-party code copied.
