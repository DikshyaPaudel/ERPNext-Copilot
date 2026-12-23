# ERPNext Copilot

> Ask your ERPNext site to do things, in plain English. A self-built Gemini-powered agent for ERPNext, running as a real installed Frappe app.

![Hero — revenue by customer](docs/screenshots/1stt.png)

**Contents:** [What it does](#what-it-does) · [Key features](#key-features) · [Screenshots](#screenshots) · [Quick start](#quick-start) · [Tools](#tools-at-a-glance) · [Architecture](#architecture) · [Security notes](#security-notes) · [Evaluation](#evaluation) · [Known limitations](#known-limitations)

---

## What it does

Type things you would normally click through ERPNext's UI for:

- *"Show me sales invoices grouped by customer."*
- *"Create a doctype called Vehicle Maintenance Log with fields Vehicle, Date, Cost."*
- *"Build a bar chart of sales invoices by customer and add it to the Selling dashboard."*
- *"What is the total outstanding Sales Invoice amount and total Delivery Note value?"*
- *"Preview the file I just uploaded before I import it."*

Gemini decides which tool to call. Every tool runs as **your actual logged-in ERPNext user**, so permissions are enforced natively by Frappe — no shared API key, no permission bypass.

---

## Key features

**Permission-safe reads.** Every read uses `frappe.get_list()`, not `frappe.get_all()`. The difference matters: `frappe.get_all()` explicitly skips Frappe's row-level permission and match-condition filtering. An early version of this project used `get_all()` throughout and called itself "permission-respecting" — it wasn't. Every read was audited and fixed.

**Confirmation before every write.** Anything that changes data stops and shows a human-readable action card — not a raw JSON dump — before it runs. The card shows exactly what will be created, which fields, and where it will go.
![DocType creation](docs/screenshots/2nd.png)
![Confirm card for DocType creation](docs/screenshots/confirm.png)

**Permanent, tamper-resistant audit log.** Every write the agent proposes is logged to a `Copilot Tool Call` record the moment it's proposed — before the user even sees the confirm dialog. The controller blocks editing the tool name and arguments after creation, so the record can't be rewritten after the fact. Deleting a conversation from the sidebar does not erase the audit entries for what it did.

**Persistent conversation history.** A left sidebar lists past conversations, auto-titled from your first message, grouped by Today / Yesterday / Older. Switch between threads or start a new one without losing anything.

![Sidebar grouped by date](docs/screenshots/sidebar.png)

**Live streaming with tool-call status.** Replies stream word by word. A status chip appears the moment a tool is dispatched ("✓ Calling aggregate_documents...") so a multi-step request never looks frozen.

**Markdown rendering.** Agent replies render tables, bold text, and lists properly. The renderer is self-contained — no dependency on whether `frappe.markdown()` has GFM tables enabled.

**Gemini thinking-model support.** `gemini-3.6-flash` is a thinking model. Its internal reasoning (the "Wait, let's check..." monologue) is filtered from replies and never shown to the user or streamed to the browser.

**Measured, not just demoed.** The agent has an eval suite: single-prompt tool-selection cases, multi-step flows that run through the real agent loop with fake tools, and a test for how Google errors are handled. It has already found real bugs, including a prompt/code inconsistency and a crash in the error handler. See [Evaluation](#evaluation).

---

## Screenshots

| | |
|---|---|
| ![Revenue table](docs/screenshots/1stt.png) | ![Confirm card chart](docs/screenshots/dashboardconfirm.png) |
| *Revenue by customer — live ERPNext data in a real table* | *Human-readable confirm card before creating a chart* |

| | |
|---|---|
| ![Success with link](docs/screenshots/dashboard_success.png) | ![Chart on dashboard](docs/screenshots/chart_creation.png) |
| *Success reply with a clickable link to the created object* | *The chart landed in ERPNext's Selling dashboard* |

| | |
|---|---|
| ![Light mode](docs/screenshots/light_theme.png) | ![Dark mode](docs/screenshots/dark_theme.png) |
| *Light mode* | *Dark mode — follows ERPNext's own theme toggle* |

![Audit log](docs/screenshots/log.png)
*Every write is logged — who, what tool, what arguments, confirmed or cancelled*

---

## Quick start

```bash
# from your bench directory
bench get-app <this-repo-url>
bench --site your-site install-app erpnext_copilot
bench --site your-site migrate        # creates the conversation and audit-log tables

# get a free key from https://aistudio.google.com/apikey
bench --site your-site set-config gemini_api_key "your-key"
```

**Web chat UI:** visit `/app/copilot_chat` on your site.

**Console:**
```bash
bench --site your-site console
```
```python
from erpnext_copilot.custom_code.gemini_agent import run
run()
```

> **Note on rate limits.** The Gemini free tier is tight for `gemini-3.6-flash`: about 5 model calls per minute and 20 per day on the project this was built on (limits change, so check AI Studio → Rate Limit). A multi-step request (query → create chart → add to dashboard) can use 4–6 calls. If you run out, the app retries transient errors, falls back to `gemini-2.5-flash`, and otherwise tells you roughly how long to wait.

---

## Tools at a glance

| Category | Tools |
|---|---|
| Search & fetch | `search_documents`, `search_doctype`, `fetch`, `search` |
| Aggregation — single doctype | `aggregate_documents`, `list_invoices` |
| Aggregation — cross-doctype | `cross_doctype_summary` |
| Schema | `get_doctype_fields` |
| Files & import | `read_uploaded_file`, `clean_uploaded_file`, `import_data_to_doctype` |
| Reports | `find_reports`, `save_report` |
| Create *(confirmed before running)* | `create_doctype`, `create_dashboard_chart`, `add_chart_to_dashboard` |
| Dashboards | `list_dashboards` |

`aggregate_documents` and `search_documents` work against **any DocType** — they take a `doctype` parameter rather than being hardcoded per document type, and validate every field name against Frappe's real metadata before building a query.

`cross_doctype_summary` handles the one case `aggregate_documents` cannot: a summary where each row is a different doctype entirely (e.g. total outstanding Sales Invoice amount alongside total Delivery Note value in one answer). Report Builder is scoped to a single doctype, so this always answers live in chat and is never saved as a report.

---

## Architecture

```
User message (console or web chat)
        │
        ▼
Gemini — decides which tool to call, in a loop so a single
message like "show X, then create Y" can chain multiple calls
        │
        ├─ read tool ──► dispatched immediately
        │
        └─ write tool ─► logged to Copilot Tool Call (Awaiting Confirmation)
                          │
                          ▼
                    user confirms/cancels in the browser
                          │
                          ▼
        Tool dispatch → api.py (@frappe.whitelist() methods)
        │
        ▼
frappe.get_list() / frappe.get_doc() + check_permission()
        │   runs as the real logged-in user — row-level permissions
        │   enforced natively by Frappe, not by this app
        ▼
ERPNext database
```

Two front ends share the same tool layer: `gemini_agent.py` (console REPL) and `agent_api.py` (whitelisted HTTP endpoints for the web chat). The console REPL keeps history in memory; the web chat persists it, since HTTP has no equivalent persistent process.

**Persistence** — two custom DocTypes, scoped by Frappe's own `if_owner` permission:

- **Copilot Conversation** — one record per chat thread. Title, serialized Gemini history, last-message timestamp. The sidebar lists these; `ask_agent` loads and saves one on every turn.
- **Copilot Tool Call** — one record per write-tool invocation. Logged the moment the model proposes it (`Awaiting Confirmation`) and resolved once the user decides (`Success` / `Error` / `Cancelled`). Independent of conversation history. Controller blocks editing `tool_name` and `arguments` after creation.

**Streaming** — replies stream over Frappe's built-in realtime (Socket.IO) channel via `frappe.publish_realtime`. Gemini thinking-model parts (`thought=True`) are collected into history (required by some model versions) but never streamed to the browser.

**History trimming** — the full history is cached (Gemini 3.x requires `thought_signature` on function-call parts to survive round-trips), but only the last 8 genuine user turns are sent per model call. The trim cuts at real conversational turn boundaries, never in the middle of a tool-call chain — a fixed object-count slice was the original implementation and caused `400 INVALID_ARGUMENT` errors on multi-step requests.

**Error handling** — model calls retry on transient errors (429, 500, 503, 504) and fall back to `gemini-2.5-flash` if the primary model keeps failing. A daily-quota 429 skips straight to the fallback model, since waiting seconds cannot help. If nothing is left to try, a rate-limit error reports how long to wait (for example "about 21 hours") using the delay Google sends, and an overload error says so. Unexpected failures (tool errors, model errors) are logged to Frappe's Error Log at `/app/error-log` with a full traceback, and a short message naming the exception type is shown in the chat. This path has its own test (`evals/test_error_handling.py`), added after the evals found that the rate-limit handler referred to a class that did not exist.

---

## Security notes

- `frappe.get_all()` is never used. Every read uses `frappe.get_list()` so Frappe's row-level permission and match-condition filtering applies.
- `frappe.get_doc()` is always followed by an explicit `check_permission("read")` call — `get_doc` alone checks nothing.
- No raw SQL is generated by the model. `aggregate_documents` builds a parameterised query in Python from validated field names; `cross_doctype_summary` uses `frappe.get_list()` with aggregate expressions. The model supplies field names and filter values, never query text.
- Write tools (`create_doctype`, `create_dashboard_chart`, `add_chart_to_dashboard`, `import_data_to_doctype`, `save_report`) require explicit user confirmation and are logged before execution.
- The audit log controller blocks post-creation edits to `tool_name` and `arguments` so the record cannot be altered after the fact.

---

## Evaluation

The agent can write to a real ERP, so its behavior is measured, not just tried by hand. The `erpnext_copilot/evals/` folder holds a small hand-written eval suite and a harness that runs every case several times. Full guide: [`erpnext_copilot/evals/README.md`](erpnext_copilot/evals/README.md).

**What it checks today:** given one user message, does the model pick the right *first* tool call (or correctly call none)? Tools are never executed, so no data is touched. Cases are split into two suites:

| Suite | Cases | Question it answers |
|---|---|---|
| Regression | 18 | Did I break something that used to work? Expected to stay near 100% |
| Capability | 13 | What is harder or vaguer, and where can it improve? |

Each case is run 3 times and scored two ways: **pass@1** (share of all trials that passed) and **pass^3** (share of cases that passed *every* trial). The gap between them shows flaky behavior that a single run hides. Google quota or overload errors are counted separately and never as agent failures.

### Multi-step flows

A second eval runs short conversations through the **real** `ask_agent` and `confirm_pending_action`, with in-memory fake tools, and checks the end state: is the chart actually on the dashboard, did a cancelled action really not execute, did the reply claim something that never happened, does the audit log match what the user decided. Eight flows exist so far. Everything the flows write to the site is rolled back.

### Results

Latest run on `gemini-3.5-flash-lite` (free tier), 32 cases, 3 trials each, 0 infra errors (one CSV case was parked afterwards). The first run, on 17 cases, scored 97% / 91% on regression and 100% / 100% on capability.

| Suite | pass@1 | pass^3 |
|---|---|---|
| Regression | 98% | 94% |
| Capability | 90% | 86% |

These scores are for Flash-Lite, not the `gemini-3.6-flash` model the app uses, because the free tier allows only 20 calls a day on the latter. Adding harder cases took the capability suite out of saturation, so it now shows where the agent is weak.

### What the evals found

- **My first 3 failures were bad tests, not a bad model.** The system prompt tells the agent to look things up before acting, so cases that only accepted the final tool as the first call were too strict. I widened them and recorded the change.
- **A prompt and code inconsistency.** The system prompt told the model to ask for confirmation in text before `create_doctype`, and the app also shows a confirmation dialog. Depending on the run, users were asked once or twice (`r08` passed 6 of 8 trials). I removed the text confirmation from the prompt, and `r08` then passed 18 of 18.
- **A side effect, caught by comparing prompts.** Running the old and new prompts on the same cases showed the change coincided with the agent proposing a write more often when pushed (an import into `User` in 5 of 28 trials, versus 0 of 8 before; small samples). Proposals still stop at the confirmation dialog. Narrowing the wording did not measurably help, so I track the case (`c07`) as an open problem.
- **Two real bugs, found by a multi-step flow.** After a confirmed write, the loop could re-ask the model without answering its pending function call, which Gemini rejects with a 400. On top of that, the code referred to a `RateLimitError` that had never been defined, so the error handler itself crashed and a rate-limit error could not show its "wait N hours" message. The second bug is fixed and covered by a test that needs no quota. The first is reproduced by a flow on every run, and the fix is being verified.
- **The agent sometimes guesses.** Asked to create a doctype with fields but no types, it once chose Data and Select on its own (`r15`), against a rule in its own prompt.
- **The agent sometimes drops part of a request.** For "show me last month's sales" it searched invoices but ignored "last month" (`c08`). I left that case failing instead of widening it.

### Run it

```bash
# from your bench directory; EVAL_MODEL and EVAL_SLEEP are optional
EVAL_SLEEP=5 EVAL_MODEL=gemini-3.5-flash-lite \
  bench --site your-site execute erpnext_copilot.evals.tool_selection.run

# multi-step flows against the real agent loop with fake tools
bench --site your-site execute erpnext_copilot.evals.flows.run --kwargs "{'k': 3}"
```

### What it does not cover yet

- The tool-selection eval checks only the first tool decision. The 8 flows are hand-written, use fake tools and have only been run with one trial each so far (6 of 8 passed).
- The flows replace the model call, so the streaming path and the request timeout are not covered.
- Whether a reply claims something that did not happen is judged by a crude text rule, not an LLM judge.
- The dataset is small (31 active cases), so scores can move a lot when cases are added. Some cases were widened after I saw results.
- The CSV import flow is not covered yet. A case is parked until I have tested the flow by hand.
- Not every tool has a case yet (for example `find_reports`, `save_report` and `cross_doctype_summary`).

---

## Known limitations

- **No update/submit/cancel/delete tools yet.** Every write tool only creates something new. Marking an invoice paid, submitting a Purchase Order, or reassigning a ticket still requires the regular ERPNext UI.
- `clean_uploaded_file` makes a separate blocking Gemini call on top of the main loop — not yet moved to a background job.
- **The agent sometimes guesses or drops part of a request.** The evals caught it choosing field types nobody gave it, and ignoring "last month" in a sales query. These are open, tracked cases, not fixed problems.
- **Test coverage is partial.** See [Evaluation](#evaluation) for what is and is not covered, including streaming, the request timeout and the CSV import flow.

---

## License

MIT