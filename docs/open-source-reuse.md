# Upstream reuse and evaluation register

Reviewed public documentation (2026-12-01). No third-party implementation
copied from candidate CAD MCP repositories in this iteration.

| Upstream | Evidence | Adoption |
| --- | --- | --- |
| ezdxf | https://ezdxf.readthedocs.io/en/stable/dxfentities/lwpolyline.html and https://ezdxf.readthedocs.io/en/stable/blocks/insert.html | Existing dependency; use LWPOLYLINE.virtual_entities() now; INSERT transformations later with explicit tests and source lineage |
| Official MCP Python SDK | https://github.com/modelcontextprotocol/python-sdk | Existing 1.x dependency; ToolAnnotations now tested over stdio; later evaluate 2.x migration separately |
| Agent Skills specification | https://github.com/agentskills/agentskills | Skill reference directory and on-demand tool contracts; official validator not yet integrated |
| AutoCAD-MCP | https://github.com/U-C4N/Autocad-MCP | Candidate reference: native vs headless backend, object history/diff. README claims only; not an adoption decision |
| autocad-mcp | https://github.com/C48H74/autocad-mcp | Candidate reference: workspace isolation, block attributes and audit logs. Not imported |
| mcp-cad | https://github.com/korals-ai/mcp-cad | Candidate reference: entity queries and bounded output. Not imported |

Before adding any new dependency or copying third-party code: check license,
upstream maintenance, security and version compatibility, choose a narrow
integration, then demonstrate a measurable gain with reproducible tests.
Prefer direct libraries over duplicating an entire external MCP server.
Our own engineering rules, evidence binding, CAD semantics and defect benchmark
remain the differentiating work. Candidate project descriptions are not verified
production-readiness evidence.

This change adds source handles for supported straight wall segments and
read-only protocol hints. It does not implement nested block expansion, curved
walls, actual clear openings, or route topology. No benchmark labels changed;
only the polyline case graduates from known-gap status to a required gate.

Next reuse increment: ezdxf INSERT.matrix44() for nested block geometry, rather than manually implementing base-point/rotation/scale transforms. See docs/nested-cad-geometry.md for supported domain, source lineage and limitations. Upstream: https://ezdxf.readthedocs.io/en/stable/blocks/insert.html .
