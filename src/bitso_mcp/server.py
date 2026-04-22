"""Bitso MCP stdio server entry point."""

from __future__ import annotations

import asyncio
import sys

from mcp.server import Server
from mcp.server.stdio import stdio_server

from . import config
from .tools import register_tools


def build_server() -> Server:
    server = Server("bitso-mcp")
    register_tools(server)
    return server


async def _run() -> None:
    server = build_server()
    print(
        f"[bitso-mcp] starting in mode={config.get_mode()}",
        file=sys.stderr,
        flush=True,
    )
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


def main() -> None:
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
