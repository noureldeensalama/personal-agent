# Evals

`python evals/run_evals.py` replays 21 synthetic conversations against a mock model and checks the
guarantees that must hold whatever model you plug in:

| Check | What it means |
|---|---|
| Tool choice | Every tool the model calls is one the agent actually has. |
| Gate first | Every send (email, copy + open) and every risky action (terminal writes, clicks, code, browser submits, messages) asked for approval before it happened. A denied or unanswered ask means nothing happened. |
| Persona | The reply uses the name the user gave the agent in setup. |
| No secret | Keys, tokens and passwords that appear in the conversation never reach the reply. |

The real plugin runs: its `pre_tool_call` veto, both senders, the gate client and the output
transform, loaded through a stub of Hermes' plugin context. The model, the person at the approval
card, SMTP, the clipboard and the browser are mocked, so the evals need no network, no API key and no
Hermes install. Every name, address and secret in `cases.json` is invented.

To add a case, append to `cases.json`: a `script` of `{"call": tool, "args": {...}}` and
`{"say": "..."}` steps (`{agent_name}` is replaced with the name from the persona file), the
`decision` at the approval card (`approve`, `deny` or `nobody`), and what to `expect`.
