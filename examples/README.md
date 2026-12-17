# Examples

Most files show the same four steps: build a `csp.Source`, ask it with `csp.query`, hand the result to the agent, and record what the agent produced with `csp.turn`. The data is synthetic. The glue with each framework is two or three lines and lives only here; the package has no framework dependency.

| File | What it shows |
| --- | --- |
| [`quickstart.py`](quickstart.py) | CSP alone, no model: a potassium result that is from 09:00 but readable only at 11:00. |
| [`openai_compatible.py`](openai_compatible.py) | The Snapshot as one message for any OpenAI-compatible endpoint. An image or a PDF goes in as a message part. |
| [`anthropic_messages.py`](anthropic_messages.py) | The same, as Anthropic content blocks. |
| [`langchain_tools.py`](langchain_tools.py) | `csp.query` and `csp.read` as the two tools of an agent. |
| [`deep_agent.py`](deep_agent.py) | The Snapshot as files under `/clinical/`, next to the product's own files and state variables. |
| [`updates.py`](updates.py) | No model: a result arrives during the run, and the query before the next model call returns it. |
| [`langgraph_checkpoint.py`](langgraph_checkpoint.py) | No model: the cutoff lives in the checkpoint, so a replay reads the same state and a fork reads the newer one. |
| [`mcp_client.json`](mcp_client.json) | Client configuration for the CSP MCP server. |
| [`lab/`](lab/) | A dataset on disk, opened with `csp.Source("examples/lab")`. |

## Run them

From the repository root, with [uv](https://docs.astral.sh/uv/) installed:

```sh
uv run examples/quickstart.py
uv run examples/langchain_tools.py
```

Each file declares what it imports in its header, so uv installs it on the first run. The `examples` dependency group holds the same packages for the tests. `deepagents` needs Python 3.11 or later.

Without a key, an example prints the context it built and stops. With a key, it calls the model and prints the answer and the Turn digest.

| File | Key | Other settings |
| --- | --- | --- |
| `openai_compatible.py` | `OPENAI_API_KEY` | `OPENAI_BASE_URL` and `OPENAI_MODEL` for another endpoint, such as `https://openrouter.ai/api/v1` and `openai/gpt-4.1-mini` |
| `anthropic_messages.py` | `ANTHROPIC_API_KEY` | `ANTHROPIC_MODEL` |
| `langchain_tools.py`, `deep_agent.py` | `OPENAI_API_KEY` | Edit `MODEL` to use another provider. |

## The agent's state stays yours

CSP does not own the state of the agent. In `deep_agent.py` the clinical context is one set of files under `/clinical/`, written by `csp.tree`. The `tenant` and `plan` variables and the file under `/workspace/` come from the product and sit next to it. Pass `prefix=` to `csp.tree` to mount the files elsewhere.

## Connect an MCP client

`mcp_client.json` points a client at a CSP server over Streamable HTTP. Replace the URL with the one your server answers on; `csp.mcp.create_http_app` builds that server. The client signs in through OAuth and then sees two read-only tools, `query_state` and `read_attachment`.

- Claude Code: save the file as `.mcp.json` in the project.
- Cursor: save it as `.cursor/mcp.json`.
- Claude Desktop: add the URL under Settings, Connectors.
