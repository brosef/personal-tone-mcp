# Personal Tone MCP

A small, dependency-free MCP server for applying a file-backed personal writing
tone profile to customer replies.

The server does **not** ingest any source data. Something else (a scheduled job,
agent, or manual process) is expected to write `profile.json` and the sample
files. This MCP server reads that profile, exposes it to agents through typed MCP
tools, and can record safe feedback for future tone updates.

## Tools

- `get_tone_profile` — returns the current tone profile.
- `search_tone_examples` — searches anonymized stored examples in JSONL samples.
- `draft_customer_reply` — creates a deterministic draft using supplied facts.
  Pass `next_step` for customer-facing next-step wording; `desired_outcome` is
  only included when it is phrased for the customer.
- `validate_reply_against_tone` — flags tone mismatches in a draft.
- `record_tone_feedback` — appends redacted feedback to `feedback.jsonl`.

## Storage

Point the server at a tone-memory directory containing:

```text
profile.json
feedback.jsonl
samples/
  slack-YYYY-MM.jsonl
```

Pass any local directory with this layout.

## Run

```bash
python3 -m personal_tone_mcp.server \
  --tone-memory-dir /path/to/user/tone-memory
```

You can also set:

```bash
export PERSONAL_TONE_MEMORY_DIR=/path/to/user/tone-memory
python3 -m personal_tone_mcp.server
```

## Auggie MCP Config Example

Copy `mcp_config.example.json`, adjust the repo path and tone-memory path, then
pass it to your MCP-capable client, for example Auggie:

```bash
auggie --mcp-config /path/to/mcp_config.json
```

or non-interactively:

```bash
auggie --mcp-config /path/to/mcp_config.json -p "Draft a customer reply in my tone"
```

## Privacy Model

- The server reads a local tone profile; it does not fetch from any external service.
- Feedback is redacted before storage.
- Drafting uses only caller-supplied customer facts plus style guidance.
- The server should not be given raw customer secrets or private data.

## Test

```bash
python3 -m unittest discover -s tests
```

## Notes

This implementation uses plain JSON-RPC over MCP stdio framing and avoids third
party dependencies. It is intentionally small so it can run in local tool-provider
contexts without setup.

## License

MIT. See `LICENSE`.
