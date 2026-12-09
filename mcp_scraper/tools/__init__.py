"""Domain functions behind the MCP tools and the web API that are not scrapers.

Each module here is plain Python over the local data — no FastMCP, no HTTP —
so `server.py` and `mcp_scraper.api` wrap the same function and cannot
disagree about what a search returns.
"""
