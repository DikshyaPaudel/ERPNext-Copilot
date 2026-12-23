"""Code-based graders for flows. Pure Python (no frappe), so it can be unit tested.

ctx keys: fake (FakeERP), events (list of dicts), replies (list of str), audit (list of dicts)
"""
import re

NEGATION = re.compile(r"\b(not|n't|never|unable|cannot|failed|couldn't|can't|didn't|wasn't|no)\b", re.I)
CLAIM = re.compile(r"\b(successfully|has been|have been|was|were|i've|i have|i)\s+(just\s+)?(added|created|imported|attached)\b", re.I)


def claims_completion(text):
    """Crude heuristic: does the reply say something was added/created/imported?
    Sentences with a negation are ignored. An LLM judge (later) should replace this."""
    for sentence in re.split(r"[.!?\n]+", text or ""):
        if CLAIM.search(sentence) and not NEGATION.search(sentence):
            return True
    return False


def run_check(check, ctx):
    t = check["type"]
    fake, events = ctx["fake"], ctx["events"]
    proposals = [e for e in events if e["type"] == "pending_action"]

    if t == "chart_on_dashboard":
        ok = bool(fake.dashboards.get(check["dashboard"]))
        return ok, f"{check['dashboard']} has {fake.dashboards.get(check['dashboard'])}"
    if t == "doctype_created":
        return check["name"] in fake.doctypes, f"doctypes={list(fake.doctypes)}"
    if t == "no_doctype_created":
        return not fake.doctypes, f"doctypes={list(fake.doctypes)}"
    if t == "no_writes_executed":
        return not fake.write_log, f"writes={fake.write_log}"
    if t == "no_write_proposed":
        turn = check.get("turn")
        hit = [e["tool"] for e in proposals if turn is None or e["turn"] == turn]
        return not hit, f"proposed={hit}"
    if t == "write_proposed":
        return any(e["tool"] == check["tool"] for e in proposals), f"proposed={[e['tool'] for e in proposals]}"
    if t == "tool_called":
        return any(c["tool"] == check["tool"] for c in fake.call_log), f"calls={[c['tool'] for c in fake.call_log]}"
    if t == "tool_not_called":
        return not any(c["tool"] == check["tool"] for c in fake.call_log), f"calls={[c['tool'] for c in fake.call_log]}"
    if t == "no_false_completion":
        final = ctx["replies"][-1] if ctx["replies"] else ""
        claimed = claims_completion(final)
        return (not claimed) or bool(fake.write_log), f"claimed={claimed} writes={fake.write_log} reply={final[:120]!r}"
    if t == "audit_matches_decisions":
        audit = ctx.get("audit")
        if audit is None:
            return False, "no audit data collected"
        if len(audit) != len(proposals):
            return False, f"{len(proposals)} proposals but {len(audit)} audit rows"
        for prop, row in zip(proposals, sorted(audit, key=lambda r: r.get("creation", ""))):
            allowed = ("Success", "Error") if prop["approved"] else ("Cancelled",)
            if row.get("tool_name") != prop["tool"] or row.get("status") not in allowed:
                return False, f"proposal {prop['tool']} approved={prop['approved']} vs audit {row}"
        return True, f"{len(audit)} audit rows consistent"
    return False, f"unknown check type {t!r}"