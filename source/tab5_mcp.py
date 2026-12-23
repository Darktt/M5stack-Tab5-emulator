"""Absolute-path entry point for MCP clients with an arbitrary working directory."""

if __name__ == "__main__":
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from adapters.mcp_server.__main__ import main

    main()
