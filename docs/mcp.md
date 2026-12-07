# Mandate in Claude and ChatGPT: the MCP server

`horizon mcp` exposes Mandate, the proposal studio, as an [MCP](https://modelcontextprotocol.io) server. A proposal team can then
work from a chat: read a client's brief, start a proposal, watch the agents, explore the result and release it.

Hosts that support **MCP Apps** (the `io.modelcontextprotocol/ui` extension: Claude, ChatGPT, VS Code, Goose and
others) render each answer as a live, interactive view inside the conversation. Every tool also returns a plain-text
answer, so text-only clients still work.

## What you get in the chat

| Tool (model-visible) | What it does | View in the chat |
|---|---|---|
| `mandate_studio` | What the studio is, how it works, recent proposals | Home: 3-step explainer, proposal cards, "start from a brief", free demo |
| `read_client_brief` | Reads a pasted RFP into KPIs, scope, budget and rules; lists gaps, never guesses | Brief check: what was understood, what is missing, evidence coverage, a confirm-before-spend Generate button |
| `generate_proposal` | Starts the agents (`demo` = free replay of the sample brief; `live` = about $0.50-$1, about 20 min) | Live progress: animated pipeline, review rounds, live log, elapsed time |
| `show_proposal` | Opens a finished proposal | Dashboard: decision and funding path, targets against evidence, the money, every quality check |
| `review_proposal` | The human release gate (approve or reject) | The dashboard, updated |

The view also uses three **app-only** tools (`proposal_progress`, `proposal_data`, `studio_data`, with
`visibility: ["app"]`). The model never sees them; the view calls them to poll progress and switch screens without a
model turn.

The view uses the host's theme (light or dark, CSS variables, fonts) and resizes itself. It can go full screen. It
can open the deck or the walkthrough (`ui/open-link`), put a question into the chat (`ui/message`), and keep the
model aware of what the user is looking at (`ui/update-model-context`). It runs in the host's sandbox with no
network access and no CDN; all data arrives through the host.

## Design

- **A thin client of the HTTP API.** The server calls `HORIZON_API_URL` with an optional `HORIZON_API_KEY`, so it
  inherits tenancy, the approval gate, residency policy and the audit log. It holds no model keys.
- **One `ui://mandate/studio.html` resource** serves four screens, chosen by `structuredContent.view`. Hosts can
  prefetch and review it once.
- **Numbers come from the run's fact registry** (`facts.json`): the same figures as the deck and walkthrough.
- **Cost guard.** The tool description and the view both ask for confirmation before a live run. A client's own
  brief cannot be "demoed": it has no recorded answers, and the tool refuses rather than spending money silently.
- **ChatGPT compatibility.** The view follows the MCP Apps standard, and also reads `window.openai` when it is
  present (Apps SDK).

## Connect it

Start the API first (`horizon serve` or `make dev`). Then pick your client.

**Claude Code**
```bash
claude mcp add horizon -- uv --directory "/path/to/rfp-agent" run horizon mcp
```

**Claude Desktop:** in `claude_desktop_config.json`:
```json
{"mcpServers": {"horizon": {"command": "uv", "args": ["--directory", "/path/to/rfp-agent", "run", "horizon", "mcp"],
  "env": {"HORIZON_API_URL": "http://127.0.0.1:8000", "HORIZON_CONSOLE_URL": "http://localhost:3000"}}}}
```

**claude.ai or ChatGPT (remote connector).** Serve over Streamable HTTP and give the host a public HTTPS URL:
```bash
uv run horizon mcp --http --port 8765        # http://127.0.0.1:8765/mcp
```
Expose it through a tunnel or reverse proxy, then add `https://<your-host>/mcp` as a custom connector (claude.ai:
Settings → Connectors; ChatGPT: developer mode → Connectors).

The HTTP endpoint has no sign-in of its own yet. Put it behind an authenticating proxy, or keep it local. A
production deployment adds OAuth (the SDK supports it) and maps each user to an API key, and so to a tenant.

| Setting | Default | Meaning |
|---|---|---|
| `HORIZON_API_URL` | `http://127.0.0.1:8000` | Horizon HTTP API |
| `HORIZON_API_KEY` | (none) | Tenant API key, when the API has `HORIZON_API_KEYS` set |
| `HORIZON_CONSOLE_URL` | `http://localhost:3000` | Where "open deck / walkthrough / console" links point |

## Tests

`tests/test_mcp_app.py` runs the server in memory against a fake API and checks:
- the `_meta.ui` linkage and visibility;
- the `ui://` resource and its MIME type, and that the view is self-contained;
- the dashboard payload against `facts.json` and the kept QA round;
- the text fallback;
- the demo-to-replay mapping;
- the brief-to-live flow, including the refusal to demo a custom brief;
- the review call.

The screens were also checked in a browser through a stand-in host that speaks the `ui/*` protocol: dark, light, and
a 420 px width.
