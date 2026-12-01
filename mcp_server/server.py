"""Local stdio MCP server; optional dependency in requirements.txt."""
from typing import Any
from mcp.server.fastmcp import FastMCP
import adapter

mcp = FastMCP("dwg-ai-review")


@mcp.tool()
def inspect_dxf(drawing: str) -> dict[str, Any]:
    """Inspect input quality and semantic layer counts for a relative DXF path."""
    return adapter.inspect(drawing)


@mcp.tool()
def screen_clear_width(drawing: str, min_width_mm: float,
                       wall_layer: str = "WALL") -> dict[str, Any]:
    """Screen geometric width candidates using a caller-supplied test threshold; not compliance."""
    return adapter.width(drawing, min_width_mm, wall_layer)


@mcp.tool()
def screen_egress(drawing: str, category: str, fire_rating: str, floors: str,
                  room_layer: str = "ROOM", exit_layer: str = "EXIT") -> dict[str, Any]:
    """Screen sampled Euclidean lower bounds with provisional limits; not actual egress paths."""
    return adapter.egress(drawing, category, fire_rating, floors, room_layer, exit_layer)


@mcp.tool()
def search_rules(query: str, limit: int = 5) -> dict[str, Any]:
    """Retrieve public rule candidates, never attest source validity or applicability."""
    return adapter.search(query, limit)


@mcp.tool()
def summarize_screenings(plan: list[str],
                         screenings: dict[str, Any]) -> dict[str, Any]:
    """Report coverage of an independently declared plan; screening never resolves compliance."""
    return adapter.coverage(plan, screenings)


if __name__ == "__main__":
    mcp.run(transport="stdio")
