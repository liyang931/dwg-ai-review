"""Local stdio MCP server; optional dependency in requirements.txt."""
from typing import Any
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
import adapter

mcp = FastMCP("dwg-ai-review")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False)


@mcp.tool(annotations=READ_ONLY)
def inspect_dxf(drawing: str) -> dict[str, Any]:
    """Inspect input quality and semantic layer counts for a relative DXF path."""
    return adapter.inspect(drawing)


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


if __name__ == "__main__":
    mcp.run(transport="stdio")
