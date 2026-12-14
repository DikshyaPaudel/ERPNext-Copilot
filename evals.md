## Evaluation

The agent can write to a real ERP, so its behavior is measured, not just tried by hand. The `erpnext_copilot/evals/` folder holds a small hand-written eval suite and a harness that runs every case several times. Full guide: [`erpnext_copilot/evals/README.md`](erpnext_copilot/evals/README.md).

**What it checks today:** given one user message, does the model pick the right *first* tool call (or correctly call none)? Tools are never executed, so no data is touched. Cases are split into two suites:

| Suite | Cases | Question it answers |
|---|---|---|
| Regression | 10 | Did I break something that used to work? Expected to stay near 100% |
| Capability | 7 | What is harder or vaguer, and where can it improve? |

Each case is run 3 times and scored two ways: **pass@1** (share of all trials that passed) and **pass^3** (share of cases that passed *every* trial). The gap between them shows flaky behavior that a single run hides. Google quota or overload errors are counted separately and never as agent failures.

### Results

Run on `gemini-3.5-flash-lite` (free tier), 17 cases, 3 trials each, 0 infra errors:

| Suite | pass@1 | pass^3 |
|---|---|---|
| Regression | 97% | 91% |
| Capability | 100% | 100% |

These scores are for Flash-Lite, not the `gemini-3.6-flash` model the app uses, because the free tier allows only 20 calls a day on the latter. The capability suite is saturated, so it needs harder cases before it says much.

### What the evals found

- **My first 3 failures were bad tests, not a bad model.** The system prompt tells the agent to look things up before acting, so cases that only accepted the final tool as the first call were too strict. I widened them and recorded the change.
- **A prompt and code inconsistency.** The system prompt told the model to ask for confirmation in text before `create_doctype`, and the app also shows a confirmation dialog. Depending on the run, users were asked once or twice (`r08` passed 6 of 8 trials). I removed the text confirmation from the prompt, and `r08` then passed 18 of 18.
- **A side effect, caught by comparing prompts.** Running the old and new prompts on the same cases showed the change made the agent slightly more willing to *propose* a write when pushed (for example, an import into `User`). Proposals still stop at the confirmation dialog. I narrowed the wording and track the case (`c07`) as an open problem.

### Run it

```bash
# from your bench directory; EVAL_MODEL and EVAL_SLEEP are optional
EVAL_SLEEP=5 EVAL_MODEL=gemini-3.5-flash-lite \
  bench --site your-site execute erpnext_copilot.evals.tool_selection.run
```

### What it does not cover yet

- Only the first tool decision is checked. Multi-step flows (for example, whether a chart really ends up on the dashboard) and the reply text are not.
- The confirmation gate itself is not tested automatically.
- The dataset is small (17 cases), so scores can move a lot when cases are added. Some cases were widened after I saw results.
- Not every tool has a case yet (for example `find_reports`, `save_report` and `cross_doctype_summary`).