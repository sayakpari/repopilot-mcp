# Connecting an MCP client (local, stdio)

Before you start, finish docs/TOKEN_SETUP.md so `.env` contains `GITHUB_TOKEN` and
`REPOPILOT_ALLOWED_REPOS`. Replace `D:\path\to\repopilot-mcp` below with your project folder.

## MCP Inspector (browser UI for testing)

Inspector needs Node.js. The current Inspector docs list Node.js 22.23.4+, 24.22.1+ or 26.12.1+
([docs](https://modelcontextprotocol.io/docs/tools/inspector)). Check with `node --version`.

```powershell
cd D:\path\to\repopilot-mcp
npx @modelcontextprotocol/inspector .venv\Scripts\python.exe -m repopilot
```

1. A browser tab opens (the URL contains a one-time token; don't share it).
2. Transport should already read **STDIO**. Click **Connect**.
3. Open **Tools** → **List Tools**. You should see the repopilot-mcp tools, each marked read-only.
4. Pick `get_repository`, enter `owner` and `repo` from your allowlist, click **Run Tool**.
5. Try a repository that is **not** on the allowlist: the result must be an error saying so.

The server reads `.env` from the current folder, which is why you `cd` into the project first.
Logs appear in the Inspector's server-notifications/stderr pane, never in the protocol stream.

## Claude Desktop

1. Open Claude Desktop → **Settings** → **Developer** → **Edit Config**. This opens
   `%APPDATA%\Claude\claude_desktop_config.json`.
2. Add repopilot-mcp (keep any servers you already have):

   ```json
   {
     "mcpServers": {
       "repopilot": {
         "command": "D:\\path\\to\\repopilot-mcp\\.venv\\Scripts\\python.exe",
         "args": ["-m", "repopilot"],
         "env": {
           "REPOPILOT_ENV_FILE": "D:\\path\\to\\repopilot-mcp\\.env"
         }
       }
     }
   }
   ```

   The token stays in your project's `.env`; Claude's config only stores the path to it.
   Use double backslashes in JSON paths.
3. Fully quit Claude Desktop (system tray → Quit) and start it again.
4. In a new chat, open the tools menu: **repopilot** should be listed with its tools.
5. Ask: *"Which repositories can you see?"* Claude should call `list_repositories`.

**If it does not appear:** check `%APPDATA%\Claude\logs\mcp-server-repopilot.log`. A line starting
`RepoPilot configuration error:` explains what is wrong. The log never contains the token.

## Smoke test without any client

```powershell
.venv\Scripts\python -m pytest tests\test_stdio_e2e.py -q
```

This starts the real server as a subprocess over stdio against a local fake GitHub.
