"""Shared helpers for all evals. No imports from erpnext_copilot.evals here."""
import json
import os
import time

import frappe
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from erpnext_copilot.custom_code.gemini_agent import TOOLS, SYSTEM_INSTRUCTION

HERE = os.path.dirname(__file__)

# Pick the model per run:  EVAL_MODEL=gemini-3.5-flash-lite bench ... execute ...
MODEL = os.environ.get("EVAL_MODEL", "gemini-3.6-flash")

# Seconds to wait between calls (raise it if you hit per-minute limits)
SLEEP_SECONDS = float(os.environ.get("EVAL_SLEEP", "4"))

RETRY_DELAYS = [5, 15, 30]

# USD per 1M tokens (input, output incl. thinking). From the pricing page in
# Dec 2026; gemini-3.6-flash doubles on 2027-01-01. Update before trusting costs.
PRICES = {
    "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
}


def estimate_cost(model, tokens_in, tokens_out):
    if model not in PRICES:
        return None
    p_in, p_out = PRICES[model]
    return tokens_in * p_in / 1e6 + tokens_out * p_out / 1e6


def get_client():
    key = frappe.conf.get("gemini_eval_api_key") or frappe.conf.get("gemini_api_key")
    return genai.Client(api_key=key)


def get_config():
    return types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION, tools=[TOOLS])


def load_cases(filename):
    path = os.path.join(HERE, "cases", filename)
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def call_model(client, contents, config, model=None):
    """Returns (response, None) or (None, error_text). Daily-quota errors are
    not retried, since waiting seconds cannot fix them."""
    model = model or MODEL
    last_error = None
    for delay in [0] + RETRY_DELAYS:
        if delay:
            time.sleep(delay)
        try:
            return client.models.generate_content(model=model, contents=contents, config=config), None
        except genai_errors.APIError as e:
            last_error = f"{e.code}: {e}"
            if "PerDay" in str(e):
                break
            if e.code not in (429, 500, 503, 504):
                break
    return None, last_error


# import json
# import os
# import time

# import frappe
# from google import genai
# from google.genai import errors as genai_errors
# from google.genai import types

# from erpnext_copilot.custom_code.gemini_agent import TOOLS, SYSTEM_INSTRUCTION

# HERE = os.path.dirname(__file__)
# MODEL = "gemini-3.6-flash"
# RETRY_DELAYS = [2, 5, 10]  # seconds between retries on overload errors


# def get_client():
#     return genai.Client(api_key=frappe.conf.get("gemini_api_key"))


# def get_config():
#     return types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION, tools=[TOOLS])


# def load_cases(filename):
#     path = os.path.join(HERE, "cases", filename)
#     with open(path) as f:
#         return [json.loads(line) for line in f if line.strip()]


# def call_model(client, contents, config, model=MODEL):
#     last_error = None
#     for delay in [0] + RETRY_DELAYS:
#         if delay:
#             time.sleep(delay)
#         try:
#             return client.models.generate_content(model=model, contents=contents, config=config), None
#         except genai_errors.APIError as e:
#             last_error = f"{e.code}: {e}"
#             if e.code not in (429, 500, 503, 504):
#                 break
#     return None, last_error
