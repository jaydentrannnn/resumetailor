"""``python -m resume_tailor.mcp_server`` entrypoint for Claude Desktop."""

import sys

if __name__ == "__main__":
    if "--print-config" in sys.argv:
        # Before importing the server: no MCP SDK or logging setup needed to print.
        from resume_tailor.mcp_server.agent_config import CLIENTS, render

        index = sys.argv.index("--print-config")
        client = sys.argv[index + 1] if index + 1 < len(sys.argv) else ""
        if client not in CLIENTS:
            sys.exit(f"--print-config takes one of: {', '.join(CLIENTS)}")
        print(render(client).text)  # type: ignore[arg-type]
        sys.exit(0)
    from resume_tailor.mcp_server.server import main

    main()
