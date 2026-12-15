"""Local stdio MCP server; optional dependency in requirements.txt."""
import argparse
from pathlib import Path
from typing import Any
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
import adapter

mcp = FastMCP("dwg-ai-review")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False)


@mcp.tool(annotations=READ_ONLY)
def inspect_dxf(drawing: str, profile: str | None = None) -> dict[str, Any]:
    """Inspect a relative DXF path with an optional local layer mapping JSON."""
    return adapter.inspect(drawing, profile)


@mcp.tool(annotations=READ_ONLY)
def screen_clear_width(drawing: str, min_width_mm: float,
                       wall_layer: str = "WALL") -> dict[str, Any]:
    """Screen geometric width candidates using a caller-supplied test threshold; not compliance."""
    return adapter.width(drawing, min_width_mm, wall_layer)


@mcp.tool(annotations=READ_ONLY)
def screen_egress(drawing: str, category: str, fire_rating: str, floors: str,
                  room_layer: str = "ROOM", exit_layer: str = "EXIT") -> dict[str, Any]:
    """Screen sampled Euclidean lower bounds with provisional limits; not actual egress paths."""
    return adapter.egress(drawing, category, fire_rating, floors, room_layer, exit_layer)


@mcp.tool(annotations=READ_ONLY)
def search_rules(query: str, limit: int = 5) -> dict[str, Any]:
    """Retrieve public rule candidates, never attest source validity or applicability."""
    return adapter.search(query, limit)


@mcp.tool(annotations=READ_ONLY)
def summarize_screenings(plan: list[str],
                         screenings: dict[str, Any]) -> dict[str, Any]:
    """Report coverage of an independently declared plan; screening never resolves compliance."""
    return adapter.coverage(plan, screenings)


@mcp.tool(annotations=READ_ONLY)
def screen_design_relations(package: dict[str, Any]) -> dict[str, Any]:
    """Screen declared drawing inventory, references and same-basis observations; not compliance."""
    return adapter.design_relations(package)


@mcp.tool(annotations=READ_ONLY)
def inspect_title_blocks(drawing: str, calibration: str | None = None) -> dict[str, Any]:
    """Extract title candidates; optional relative JSON declares calibrated frame/cell bounds."""
    return adapter.title_blocks(drawing, calibration)


@mcp.tool(annotations=READ_ONLY)
def screen_quantities(drawing: str, profile: str | None = None,
                      boq: str | None = None) -> dict[str, Any]:
    """Discover component representations or measure explicit scoped profile selections."""
    return adapter.quantity(drawing, profile, boq)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path)
    args = parser.parse_args()
    if args.project_root is not None:
        try:
            adapter.configure_project_root(args.project_root)
        except adapter.ProjectInputError as exc:
            parser.error(str(exc))
    mcp.run(transport="stdio")
