"""Private stdio only. Launch from a trusted account with a read-only snapshot."""
import os
from mcp.server.fastmcp import FastMCP
from fusion_tools import FusionTools

server = FastMCP("Fusion Atlas")
tools = FusionTools(os.environ["ATLAS_SNAPSHOT"])


@server.tool()
def overview() -> dict:
    """Return release metadata and aggregate counts."""
    return tools.overview()


@server.tool()
def methodology(topic: str = "overview") -> dict:
    """Explain scope and limitations of the database."""
    if topic not in {"overview", "normal", "sequence", "confidence", "ffpm"}:
        raise ValueError("Unsupported topic")
    return tools.methodology(topic)


if __name__ == "__main__":
    server.run(transport="stdio")
