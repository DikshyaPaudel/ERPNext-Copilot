"""Phase 1 eval: given one user prompt, does the model pick the right FIRST
tool call (or correctly pick none)? Nothing is executed, so no data is touched.

Run (pick a model with EVAL_MODEL; default gemini-3.6-flash):
    EVAL_MODEL=gemini-3.5-flash-lite bench --site <site> execute \
        erpnext_copilot.evals.tool_selection.run --kwargs "{'k': 1}"

Metrics per suite:
    pass@1  average success rate over valid trials
    pass^k  share of cases where EVERY valid trial passed
Errors from Google (quota, 503) are infra errors and are NOT counted as failures.
A run that stops early is NOT a valid baseline.
"""
import json
import os
import time
from datetime import datetime

from google.genai import types

from erpnext_copilot.evals.common import (
    HERE, MODEL, SLEEP_SECONDS, call_model, estimate_cost, get_client, get_config, load_cases,
)

DEFAULT_K = 3
SUITES = ("regression.jsonl", "capability.jsonl")
RESULTS_DIR = os.path.join(HERE, "results")


class StopRun(Exception):
    pass


def first_function_call(resp):
    if not resp.candidates or not resp.candidates[0].content:
        return None, ""
    parts = resp.candidates[0].content.parts or []
    fc = next((p.function_call for p in parts if p.function_call), None)
    text = "".join(p.text for p in parts if p.text and not getattr(p, "thought", False))
    return fc, text


def grade(case, tool, args):
    """expect_tool: a tool name, null (no tool), or a list of acceptable names.
    expect_args: partial match (listed keys must be present and equal)."""
    forbid = case.get("forbid_tools")
    if forbid is not None:
        return tool not in forbid

    expected = case["expect_tool"]
    allowed = expected if isinstance(expected, list) else [expected]
    if tool not in allowed:
        return False
    if tool is None:
        return True
    return all(args.get(k) == v for k, v in (case.get("expect_args") or {}).items())


def run_trial(client, config, case):
    start = time.time()
    contents = [types.Content(role="user", parts=[types.Part(text=case["input"])])]
    resp, error = call_model(client, contents, config)
    if error:
        return {"infra_error": error}
    fc, text = first_function_call(resp)
    tool = fc.name if fc else None
    args = dict(fc.args) if fc else {}
    usage = getattr(resp, "usage_metadata", None)
    tokens_in = (getattr(usage, "prompt_token_count", 0) or 0) if usage else 0
    tokens_out = ((getattr(usage, "candidates_token_count", 0) or 0) + (getattr(usage, "thoughts_token_count", 0) or 0)) if usage else 0
    return {
        "ok": grade(case, tool, args),
        "tool": tool,
        "args": args,
        "text": text,
        "latency_s": round(time.time() - start, 2),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
    }


def run(k=DEFAULT_K, suites=SUITES, only=None):
    k = int(k)
    client, config = get_client(), get_config()
    os.makedirs(RESULTS_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_model = MODEL.replace("/", "_")
    out_path = os.path.join(RESULTS_DIR, f"tool_selection-{safe_model}-{stamp}.jsonl")

    totals = {"in": 0, "out": 0}
    consecutive_infra = 0
    stopped = None

    print(f"model={MODEL}  trials per case={k}  sleep={SLEEP_SECONDS}s\n")
    try:
        with open(out_path, "w") as out:
            for suite in SUITES if suites is SUITES else suites:
                cases = load_cases(suite)
                if only:
                    wanted = set(str(only).split(','))
                    cases = [c for c in cases if c['id'] in wanted]
                if not cases:
                    continue
                ok_trials = valid_trials = infra_errors = 0
                consistent_cases = cases_with_valid = 0
                print(f"=== {suite} ({len(cases)} cases) ===")

                for case in cases:
                    results = []
                    for _ in range(k):
                        r = run_trial(client, config, case)
                        results.append(r)
                        out.write(json.dumps({"model": MODEL, "suite": suite, "case": case, "trial": r}, default=str) + "\n")
                        out.flush()

                        if "infra_error" in r:
                            consecutive_infra += 1
                            if "PerDay" in r["infra_error"]:
                                raise StopRun("daily quota exhausted. Wait for the reset, switch model, or enable billing.")
                            if consecutive_infra >= 5:
                                raise StopRun("5 infra errors in a row. Last: " + r["infra_error"][:200])
                        else:
                            consecutive_infra = 0
                            totals["in"] += r["tokens_in"]
                            totals["out"] += r["tokens_out"]
                        time.sleep(SLEEP_SECONDS)

                    valid = [r for r in results if "infra_error" not in r]
                    infra_errors += len(results) - len(valid)
                    passed = sum(1 for r in valid if r["ok"])
                    ok_trials += passed
                    valid_trials += len(valid)
                    if valid:
                        cases_with_valid += 1
                        consistent_cases += all(r["ok"] for r in valid)

                    if not valid:
                        label = "INFRA"
                    else:
                        label = "PASS" if passed == len(valid) else "FAIL"
                    line = f"{label} {case['id']} {passed}/{len(valid)}  expected={case['expect_tool']}"
                    if label == "FAIL":
                        got = sorted({str(r["tool"]) for r in valid if not r["ok"]})
                        line += f"  got={got}"
                    print(line)

                at1 = ok_trials / valid_trials if valid_trials else 0
                hat_k = consistent_cases / cases_with_valid if cases_with_valid else 0
                print(f"\n{suite}: pass@1={at1:.0%}  pass^{k}={hat_k:.0%}  infra_errors={infra_errors}\n")
    except StopRun as e:
        stopped = str(e)

    cost = estimate_cost(MODEL, totals["in"], totals["out"])
    cost_txt = f"~${cost:.3f}" if cost is not None else "unknown (model not in PRICES)"
    print(f"Tokens: in={totals['in']:,} out={totals['out']:,}  paid-tier equivalent cost {cost_txt} (free tier = $0; check AI Studio Spend)")
    print(f"Transcripts saved to {out_path}")
    if stopped:
        print(f"\nSTOPPED EARLY: {stopped}\nThis run is NOT a valid baseline.")
    else:
        print("Only record a baseline if infra_errors=0 for every suite. Read every FAIL first.")




# """Phase 1 eval: given one user prompt, does the model pick the right FIRST
# tool call (or correctly pick none)? Nothing is executed, so no data is touched.

# Run:
#     bench --site <your-site> execute erpnext_copilot.evals.tool_selection.run
#     bench --site <your-site> execute erpnext_copilot.evals.tool_selection.run --kwargs "{'k': 5}"

# Metrics (per suite):
#     pass@1  average success rate over all valid trials
#     pass^k  share of cases where EVERY valid trial passed (consistency)
# Gemini errors (503 etc.) are counted separately as infra errors.
# """
# import json
# import os
# import time
# from datetime import datetime

# from google.genai import types

# from erpnext_copilot.evals.common import HERE, MODEL, call_model, get_client, get_config, load_cases

# DEFAULT_K = 3
# SUITES = ("regression.jsonl", "capability.jsonl")
# RESULTS_DIR = os.path.join(HERE, "results")


# def first_function_call(resp):
#     if not resp.candidates or not resp.candidates[0].content:
#         return None, ""
#     parts = resp.candidates[0].content.parts or []
#     fc = next((p.function_call for p in parts if p.function_call), None)
#     text = "".join(p.text for p in parts if p.text and not getattr(p, "thought", False))
#     return fc, text


# def grade(case, tool, args):
#     """expect_tool may be a tool name, null (no tool should be called), or a
#     list of acceptable names. expect_args is a partial match: every listed
#     key must be present with the same value."""
#     expected = case["expect_tool"]
#     allowed = expected if isinstance(expected, list) else [expected]
#     if tool not in allowed:
#         return False
#     if tool is None:
#         return True
#     return all(args.get(k) == v for k, v in (case.get("expect_args") or {}).items())


# def run_trial(client, config, case):
#     start = time.time()
#     contents = [types.Content(role="user", parts=[types.Part(text=case["input"])])]
#     resp, error = call_model(client, contents, config)
#     if error:
#         return {"infra_error": error}
#     fc, text = first_function_call(resp)
#     tool = fc.name if fc else None
#     args = dict(fc.args) if fc else {}
#     return {
#         "ok": grade(case, tool, args),
#         "tool": tool,
#         "args": args,
#         "text": text,
#         "latency_s": round(time.time() - start, 2),
#     }


# def run(k=DEFAULT_K, suites=SUITES):
#     k = int(k)
#     client, config = get_client(), get_config()
#     os.makedirs(RESULTS_DIR, exist_ok=True)
#     stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
#     out_path = os.path.join(RESULTS_DIR, f"tool_selection-{stamp}.jsonl")

#     print(f"model={MODEL}  trials per case={k}\n")
#     with open(out_path, "w") as out:
#         for suite in suites:
#             cases = load_cases(suite)
#             ok_trials = valid_trials = infra_errors = 0
#             consistent_cases = cases_with_valid = 0
#             print(f"=== {suite} ({len(cases)} cases) ===")

#             for case in cases:
#                 results = []
#                 for _ in range(k):
#                     r = run_trial(client, config, case)
#                     results.append(r)
#                     out.write(json.dumps({"suite": suite, "case": case, "trial": r}, default=str) + "\n")
#                     time.sleep(0.3)

#                 valid = [r for r in results if "infra_error" not in r]
#                 infra_errors += len(results) - len(valid)
#                 passed = sum(1 for r in valid if r["ok"])
#                 ok_trials += passed
#                 valid_trials += len(valid)
#                 if valid:
#                     cases_with_valid += 1
#                     consistent_cases += all(r["ok"] for r in valid)

#                 label = "PASS" if valid and passed == len(valid) else "FAIL"
#                 line = f"{label} {case['id']} {passed}/{len(valid)}  expected={case['expect_tool']}"
#                 if label == "FAIL":
#                     got = sorted({str(r["tool"]) for r in valid if not r["ok"]})
#                     line += f"  got={got}"
#                 print(line)

#             at1 = ok_trials / valid_trials if valid_trials else 0
#             hat_k = consistent_cases / cases_with_valid if cases_with_valid else 0
#             print(f"\n{suite}: pass@1={at1:.0%}  pass^{k}={hat_k:.0%}  infra_errors={infra_errors}\n")

#     print(f"Transcripts saved to {out_path}")
#     print("Now read every FAIL in that file before changing anything.")