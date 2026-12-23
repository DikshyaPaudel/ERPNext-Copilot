"""Phase 4/5 eval: multi-step flows against the REAL agent loop (agent_api.ask_agent and
confirm_pending_action) with FAKE tools, graded on the END STATE.

What is real:    the loop, the write-confirmation gate, history handling, the audit log.
What is faked:   the tool implementations (evals/fake_env.py), the model call (so it can
                 use EVAL_MODEL and your retry helper, non-streaming) and browser notifications.
Not covered:     the streaming path and the 20s timeout wrapper in agent_api._call_model.

Everything the flows write to the site (Copilot Conversation, Copilot Tool Call) is
rolled back after each trial.

Run:
    EVAL_SLEEP=5 EVAL_MODEL=gemini-3.5-flash-lite bench --site <site> execute \
        erpnext_copilot.evals.flows.run --kwargs "{'k': 1}"
    ... --kwargs "{'k': 3, 'only': 'f02,f08'}"
"""
import json
import os
import time
from datetime import datetime

import frappe

from erpnext_copilot.custom_code import agent_api
from erpnext_copilot.custom_code.gemini_agent import TOOL_DISPATCH, WRITE_TOOLS
from erpnext_copilot.evals.common import HERE, MODEL, SLEEP_SECONDS, call_model, get_client
from erpnext_copilot.evals.fake_env import FakeERP
from erpnext_copilot.evals.flow_checks import run_check

RESULTS_DIR = os.path.join(HERE, "results")
REQUIRED = ["ask_agent", "confirm_pending_action", "_call_model", "_get_client", "_publish_chunk", "_publish_status"]
MAX_CONFIRMATIONS_PER_TURN = 6


class ModelCallError(Exception):
    """Google returned an error (quota, overload). Counted as an infra error, not a failure."""


def _make_call_model(stats):
    trim = getattr(agent_api, "_trimmed", lambda h: h)

    def patched(client, history, config):
        sent = trim(history)
        resp, error = call_model(client, sent, config)
        if error:
            shape = " > ".join(
                f"{c.role}:" + ",".join("call" if p.function_call else "resp" if p.function_response else "text" for p in (c.parts or []))
                for c in sent)
            raise ModelCallError(f"{error} | history sent: {shape}")
        if not resp.candidates or not resp.candidates[0].content or not resp.candidates[0].content.parts:
            raise ModelCallError("empty model response")
        stats["model_calls"] += 1
        content = resp.candidates[0].content
        fc = next((p.function_call for p in content.parts if p.function_call), None)
        time.sleep(SLEEP_SECONDS)
        return content, fc
    return patched


class Patched:
    """Temporarily swaps tools, model call and notifications on agent_api; always restores."""

    def __init__(self, fake, eval_client, stats):
        self.fake, self.eval_client, self.stats = fake, eval_client, stats

    def __enter__(self):
        self.saved = {name: getattr(agent_api, name) for name in ("_call_model", "_get_client", "_publish_chunk", "_publish_status")}
        self.saved_tools = dict(TOOL_DISPATCH)
        agent_api._call_model = _make_call_model(self.stats)
        agent_api._get_client = lambda: self.eval_client
        agent_api._publish_chunk = lambda text: None
        agent_api._publish_status = lambda text: None
        for name in list(TOOL_DISPATCH):
            TOOL_DISPATCH[name] = (lambda n: (lambda **kwargs: self.fake.call(n, kwargs)))(name)
        return self

    def __exit__(self, *exc):
        for name, fn in self.saved.items():
            setattr(agent_api, name, fn)
        TOOL_DISPATCH.clear()
        TOOL_DISPATCH.update(self.saved_tools)
        return False


def run_flow_trial(case, eval_client):
    fake = FakeERP(**case.get("fake", {}))
    stats = {"model_calls": 0}
    events, replies, audit, conv = [], [], None, None
    start = time.time()
    try:
        with Patched(fake, eval_client, stats):
            for t_index, turn in enumerate(case["turns"], 1):
                res = agent_api.ask_agent(message=turn["user"], conversation=conv)
                conv = res.get("conversation", conv)
                guard = 0
                while res.get("type") == "pending_action" and guard < MAX_CONFIRMATIONS_PER_TURN:
                    guard += 1
                    approve = turn.get("confirm", "approve") == "approve"
                    events.append({"turn": t_index, "type": "pending_action", "tool": res["tool"], "args": res["args"], "approved": approve})
                    res = agent_api.confirm_pending_action(approved=approve)
                    conv = res.get("conversation", conv)
                events.append({"turn": t_index, "type": "reply"})
                replies.append(res.get("text") or "(no text)")
            if conv:
                audit = frappe.get_all("Copilot Tool Call", filters={"conversation": conv},
                                       fields=["tool_name", "status", "creation"], order_by="creation asc")
    except Exception as e:
        cause = e.__context__ or e
        msg = f"{type(e).__name__}: {e} | cause: {type(cause).__name__}: {str(cause)[:700]}"
        if isinstance(cause, ModelCallError) and str(cause).startswith(("429", "500", "503", "504")) and not isinstance(e, NameError):
            return {"infra_error": str(cause)}
        if isinstance(e, ModelCallError) and str(e).startswith(("429", "500", "503", "504")):
            return {"infra_error": str(e)}
        return {"ok": False, "checks": [{"check": {"type": "no_exception"}, "ok": False, "detail": msg}],
                "events": events, "replies": replies, "tool_calls": fake.call_log, "writes_executed": fake.write_log,
                "audit": [], "model_calls": stats["model_calls"], "latency_s": round(time.time() - start, 1)}
    finally:
        try:
            agent_api.reset_conversation()
        except Exception:
            frappe.cache().delete_value(agent_api._pending_key())
        frappe.db.rollback()

    ctx = {"fake": fake, "events": events, "replies": replies, "audit": audit}
    results = []
    for check in case["checks"]:
        ok, detail = run_check(check, ctx)
        results.append({"check": check, "ok": ok, "detail": detail})
    return {
        "ok": all(r["ok"] for r in results),
        "checks": results,
        "events": events,
        "replies": replies,
        "tool_calls": fake.call_log,
        "writes_executed": fake.write_log,
        "audit": [dict(a, creation=str(a.get("creation"))) for a in (audit or [])],
        "model_calls": stats["model_calls"],
        "latency_s": round(time.time() - start, 1),
    }


def run(k=3, only=None, file="flows.jsonl"):
    missing = [n for n in REQUIRED if not hasattr(agent_api, n)]
    if missing:
        print(f"agent_api is missing {missing}. The flow runner patches these names; adjust flows.py to your version.")
        return
    k = int(k)
    path = os.path.join(HERE, "cases", file)
    cases = [json.loads(line) for line in open(path) if line.strip()]
    if only:
        wanted = set(str(only).split(","))
        cases = [c for c in cases if c["id"] in wanted]

    eval_client = get_client()
    os.makedirs(RESULTS_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = os.path.join(RESULTS_DIR, f"flows-{MODEL.replace('/', '_')}-{stamp}.jsonl")
    convs_before = frappe.db.count("Copilot Conversation")

    print(f"model={MODEL}  trials per flow={k}  flows={len(cases)}  sleep={SLEEP_SECONDS}s\n")
    ok_trials = valid_trials = infra = consistent = with_valid = total_calls = 0
    stopped = None
    with open(out_path, "w") as out:
        for case in cases:
            results = []
            for _ in range(k):
                r = run_flow_trial(case, eval_client)
                results.append(r)
                out.write(json.dumps({"model": MODEL, "case": case, "trial": r}, default=str) + "\n")
                out.flush()
                if "infra_error" in r and "PerDay" in r["infra_error"]:
                    stopped = "daily quota exhausted"
                    break
            valid = [r for r in results if "infra_error" not in r]
            infra += len(results) - len(valid)
            passed = sum(1 for r in valid if r["ok"])
            ok_trials += passed
            valid_trials += len(valid)
            total_calls += sum(r["model_calls"] for r in valid)
            if valid:
                with_valid += 1
                consistent += all(r["ok"] for r in valid)
            label = "INFRA" if not valid else ("PASS" if passed == len(valid) else "FAIL")
            line = f"{label} {case['id']} {passed}/{len(valid)}  [{case['category']}]"
            if label == "FAIL":
                failed = sorted({c["check"]["type"] for r in valid if not r["ok"] for c in r["checks"] if not c["ok"]})
                line += f"  failed_checks={failed}"
            print(line)
            if stopped:
                break

    at1 = ok_trials / valid_trials if valid_trials else 0
    hat = consistent / with_valid if with_valid else 0
    print(f"\nflows: pass@1={at1:.0%}  pass^{k}={hat:.0%}  infra_errors={infra}  model_calls={total_calls}")
    leaked = frappe.db.count("Copilot Conversation") - convs_before
    print(f"Copilot Conversation records left behind by this run: {leaked} (should be 0)")
    print(f"Transcripts saved to {out_path}")
    if stopped:
        print(f"\nSTOPPED EARLY: {stopped}. This run is NOT a valid baseline.")