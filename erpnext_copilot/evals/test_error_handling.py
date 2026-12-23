"""Checks how the REAL agent_api._call_model reacts to Google errors, with no model call and no quota used.
(The flow evals replace _call_model, so they cannot test this path.)

Run:  bench --site <site> execute erpnext_copilot.evals.test_error_handling.run
"""
from google.genai import errors as genai_errors

from erpnext_copilot.custom_code import agent_api

DAILY = {"error": {"code": 429, "message": "Quota exceeded ... GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                   "status": "RESOURCE_EXHAUSTED", "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "73831s"}]}}


def _api_error(code, payload):
    return genai_errors.APIError(code, payload)


def run():
    if not hasattr(agent_api, "RateLimitError"):
        print("FAIL agent_api has no RateLimitError (fix 'ratelimit' not applied)")
        return
    saved_gen, saved_sleep = agent_api._generate_and_stream, agent_api.time.sleep
    agent_api.time.sleep = lambda s: None
    results = []

    def scenario(name, errors, expect):
        calls = []

        def fake(client, history, config, model):
            calls.append(model)
            if model in errors:
                raise errors[model]
            return ("ok", model)
        agent_api._generate_and_stream = fake
        try:
            got = agent_api._call_model(None, [], None)
        except Exception as e:
            got = e
        ok = expect(got, calls)
        results.append(ok)
        print(("PASS " if ok else "FAIL ") + name + f"  (got {type(got).__name__}: {str(got)[:80]}, models tried: {calls})")

    try:
        both = {agent_api.PRIMARY_MODEL: _api_error(429, DAILY), agent_api.FALLBACK_MODEL: _api_error(429, DAILY)}
        scenario("daily quota on both models -> RateLimitError with Google's delay, no wasted retries", both,
                 lambda r, c: isinstance(r, agent_api.RateLimitError) and r.retry_after == 73831.0 and len(c) == 2)
        scenario("daily quota on primary only -> fallback model answers", {agent_api.PRIMARY_MODEL: _api_error(429, DAILY)},
                 lambda r, c: r == ("ok", agent_api.FALLBACK_MODEL))
        scenario("503 on both -> ModelTimeoutError (overloaded message)",
                 {agent_api.PRIMARY_MODEL: _api_error(503, {}), agent_api.FALLBACK_MODEL: _api_error(503, {})},
                 lambda r, c: isinstance(r, agent_api.ModelTimeoutError))
        scenario("400 -> raised as is, not retried", {agent_api.PRIMARY_MODEL: _api_error(400, {})},
                 lambda r, c: isinstance(r, genai_errors.APIError) and r.code == 400 and len(c) == 1)
        text = agent_api.RateLimitError(73831.0).wait_text
        results.append(text == "about 21 hours")
        print(("PASS " if text == "about 21 hours" else "FAIL ") + f"wait text for 73831s -> {text!r}")
    finally:
        agent_api._generate_and_stream, agent_api.time.sleep = saved_gen, saved_sleep
    print(f"\n{sum(results)}/{len(results)} passed")