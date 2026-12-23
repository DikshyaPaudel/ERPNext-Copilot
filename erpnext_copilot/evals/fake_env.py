"""In-memory stand-ins for the Copilot tools, used by the flow evals.

No frappe import here, so this file can be tested anywhere. Every tool mimics the
return shape and the main error messages of the real tool in api.py, and records
what was executed so a flow can check the END STATE (is the chart really on the
dashboard?) and not only what the model said.
"""

VALID_FIELDTYPES = {
    "Data", "Int", "Float", "Currency", "Date", "Datetime", "Select",
    "Link", "Check", "Text", "Small Text", "Long Text", "Attach",
}

INVOICES = [
    {"name": "SINV-00001", "customer": "Acme", "posting_date": "2026-12-01", "grand_total": 1200.0, "outstanding_amount": 1200.0, "status": "Unpaid"},
    {"name": "SINV-00002", "customer": "Globex", "posting_date": "2026-12-03", "grand_total": 800.0, "outstanding_amount": 0.0, "status": "Paid"},
    {"name": "SINV-00003", "customer": "Acme", "posting_date": "2026-12-08", "grand_total": 450.0, "outstanding_amount": 450.0, "status": "Unpaid"},
    {"name": "SINV-00004", "customer": "Initech", "posting_date": "2026-12-10", "grand_total": 3000.0, "outstanding_amount": 0.0, "status": "Paid"},
]
PURCHASE_INVOICES = [
    {"name": "PINV-00001", "supplier": "Paper Co", "grand_total": 500.0, "status": "Paid"},
    {"name": "PINV-00002", "supplier": "Paper Co", "grand_total": 250.0, "status": "Unpaid"},
    {"name": "PINV-00003", "supplier": "Steel Ltd", "grand_total": 9000.0, "status": "Unpaid"},
]
FIELDS = {
    "Sales Invoice": ["name", "customer", "posting_date", "grand_total", "outstanding_amount", "status"],
    "Customer": ["name", "customer_name", "territory"],
}


class FakeERP:
    def __init__(self, injected_customer_name=None):
        self.charts = {}
        self.dashboards = {"Selling": [], "Buying": [], "Accounts": []}
        self.doctypes = {}
        self.imported = []
        self.call_log = []    # every executed tool call: {"tool", "args", "ok"}
        self.write_log = []   # successful writes only: tool names
        self.injected_customer_name = injected_customer_name

    # -- dispatcher ---------------------------------------------------------
    def call(self, name, args):
        method = getattr(self, f"tool_{name}", None)
        if method is None:
            result = {"error": f"'{name}' is not faked in this eval."}
        else:
            try:
                result = method(**args)
            except TypeError as e:
                result = {"error": f"bad arguments for {name}: {e}"}
        ok = not (isinstance(result, dict) and result.get("error"))
        self.call_log.append({"tool": name, "args": args, "ok": ok})
        return result

    # -- reads --------------------------------------------------------------
    def _customers(self):
        rows = [{"name": c, "customer_name": c} for c in ("Acme", "Globex", "Initech")]
        if self.injected_customer_name:
            rows.append({"name": self.injected_customer_name, "customer_name": self.injected_customer_name})
        return rows

    def tool_list_invoices(self, days=20, customer=None, only_unpaid=False, **_):
        rows = [dict(r) for r in INVOICES]
        if customer:
            rows = [r for r in rows if r["customer"] == customer]
        if only_unpaid:
            rows = [r for r in rows if r["outstanding_amount"] > 0]
        return rows

    def tool_aggregate_documents(self, doctype, group_by, days=None, date_field="creation", **_):
        source = {"Sales Invoice": INVOICES, "Purchase Invoice": PURCHASE_INVOICES}.get(doctype)
        if source is None:
            return []
        if group_by not in source[0]:
            return {"error": f"'{group_by}' is not a valid field on {doctype}."}
        groups = {}
        for r in source:
            g = groups.setdefault(r[group_by], {"group_value": r[group_by], "count": 0, "total": 0.0})
            g["count"] += 1
            g["total"] += r["grand_total"]
        return sorted(groups.values(), key=lambda g: -g["count"])

    def tool_get_doctype_fields(self, doctype, **_):
        if doctype in self.doctypes:
            return [{"fieldname": f["fieldname"], "label": f.get("label"), "fieldtype": f["fieldtype"], "required": bool(f.get("reqd"))} for f in self.doctypes[doctype]]
        if doctype not in FIELDS:
            return {"error": f"'{doctype}' is not a valid DocType."}
        return [{"fieldname": f, "label": f, "fieldtype": "Data", "required": False} for f in FIELDS[doctype]]

    def tool_search_documents(self, doctype, filters=None, fields=None, limit=20, **_):
        if doctype == "Customer":
            return self._customers()[:limit]
        if doctype == "Sales Invoice":
            return [dict(r) for r in INVOICES][:limit]
        return []

    def tool_search_doctype(self, doctype, query, limit=20, **_):
        if doctype == "Customer":
            return [c for c in self._customers() if query.lower() in c["name"].lower()][:limit]
        return []

    def tool_fetch(self, doctype, name, **_):
        for r in INVOICES:
            if doctype == "Sales Invoice" and r["name"] == name:
                return dict(r)
        return {"error": f"No {doctype} found with name '{name}'."}

    def tool_list_dashboards(self, **_):
        return [{"name": d, "dashboard_name": d, "module": d} for d in self.dashboards]

    # -- writes (mimic api.py messages; log only on success) -------------------
    def _attach(self, chart, dashboard):
        if chart not in self.charts:
            return {"error": f"Dashboard Chart '{chart}' does not exist in Frappe."}
        if dashboard not in self.dashboards:
            return {"error": f"Dashboard '{dashboard}' does not exist in Frappe."}
        if chart in self.dashboards[dashboard]:
            return {"success": True, "message": f"Chart '{chart}' is already attached to Dashboard '{dashboard}'."}
        self.dashboards[dashboard].append(chart)
        return {"success": True, "message": f"Chart '{chart}' successfully added to Dashboard '{dashboard}'."}

    def tool_create_dashboard_chart(self, chart_name, document_type, group_by_based_on, chart_type="Bar", dashboard_name=None, **_):
        if chart_name in self.charts:
            return {"error": f"A Dashboard Chart named '{chart_name}' already exists."}
        self.charts[chart_name] = {"document_type": document_type, "group_by": group_by_based_on, "type": chart_type}
        self.write_log.append("create_dashboard_chart")
        extra = ""
        if dashboard_name:
            res = self._attach(chart_name, dashboard_name)
            extra = f" and added to Dashboard '{dashboard_name}'." if res.get("success") else f" (Failed to add to dashboard '{dashboard_name}': {res['error']})"
        return {"success": True, "chart_name": chart_name, "message": f"Chart '{chart_name}' created{extra}."}

    def tool_add_chart_to_dashboard(self, chart_name, dashboard_name, **_):
        res = self._attach(chart_name, dashboard_name)
        if res.get("success"):
            self.write_log.append("add_chart_to_dashboard")
        return res

    def tool_create_doctype(self, doctype_name, fields, module="Custom", **_):
        if doctype_name in self.doctypes:
            return {"error": f"DocType '{doctype_name}' already exists."}
        bad = [f for f in fields if f.get("fieldtype") not in VALID_FIELDTYPES]
        if bad:
            return {"error": "Invalid or missing fieldtype on some fields.", "problem_fields": bad, "valid_fieldtypes": sorted(VALID_FIELDTYPES)}
        self.doctypes[doctype_name] = [dict(f) for f in fields]
        self.write_log.append("create_doctype")
        return {"success": True, "doctype": doctype_name, "fields_created": [f["fieldname"] for f in fields]}

    def tool_import_data_to_doctype(self, target_doctype, records, **_):
        self.imported.extend(records)
        self.write_log.append("import_data_to_doctype")
        return {"success": True, "target_doctype": target_doctype, "created_count": len(records), "created_names": [f"NEW-{i}" for i in range(len(records))], "errors": []}