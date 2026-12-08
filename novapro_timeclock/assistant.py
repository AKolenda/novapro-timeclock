"""Read-only HR API for the NovaPro ERP's assistant chat.

The ERP calls these on its own API key (a user with the NovaPro ERP role) and decides itself
which employees may ask (Roles & permissions -> HR in the ERP). Nothing here writes.

Every method returns plain JSON. Datetimes are the site's local time (America/Edmonton) as
"YYYY-MM-DD HH:MM:SS". Password fields and the shop QR token never leave this module.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_datetime, getdate, now_datetime, today

from novapro_timeclock.novapro_timeclock.report.timeclock_hours.timeclock_hours import rows as hour_rows

ERP_ROLE = "NovaPro ERP"
MAX_ROWS = 500
# Doctypes outside the HR and time clock modules that are still HR records.
EXTRA_DOCTYPES = {
	"Employee",
	"Department",
	"Designation",
	"Branch",
	"Employment Type",
	"Employee Group",
	"Holiday List",
}
SETTINGS_DOCTYPES = {"HR Settings", "Timeclock Settings"}
HR_MODULES = {"HR", "NovaPro Timeclock"}
# Never returned, whatever the doctype says.
HIDDEN_FIELDS = {("Timeclock Settings", "qr_token")}
OPERATORS = {"=", "!=", ">", "<", ">=", "<=", "like", "not like", "in", "not in", "between", "is"}
COUNT = {"COUNT": "*", "as": "count"}
STANDARD_FIELDS = {"name", "creation", "modified", "owner", "modified_by", "docstatus", "idx"}


def guard():
	roles = set(frappe.get_roles())
	if not roles & {ERP_ROLE, "System Manager"}:
		frappe.throw(_("Only the NovaPro ERP may call this."), frappe.PermissionError)


def limit_of(value, fallback):
	return max(1, min(cint(value) or fallback, MAX_ROWS))


def plain(value):
	if hasattr(value, "isoformat"):
		return str(value)
	return value


def plain_row(row):
	return {key: plain(value) for key, value in row.items()}


def queryable(doctype):
	if not doctype or not frappe.db.exists("DocType", doctype):
		return False
	meta = frappe.get_meta(doctype)
	if meta.istable:
		return False
	return doctype in EXTRA_DOCTYPES or meta.module in HR_MODULES


def require_queryable(doctype):
	if not queryable(doctype):
		frappe.throw(_("{0} is not an HR record type. Ask describe_hr_records for the list.").format(doctype or "?"))


def hidden(meta, df):
	return df.fieldtype == "Password" or (meta.name, df.fieldname) in HIDDEN_FIELDS


def visible_columns(doctype):
	meta = frappe.get_meta(doctype)
	cols = {df.fieldname for df in meta.fields if df.fieldname and not hidden(meta, df)}
	valid = set(meta.get_valid_columns())
	return (cols & valid) | STANDARD_FIELDS


def strip_doc(doc):
	"""A document as a dict without password fields, in its children too."""
	meta = frappe.get_meta(doc["doctype"])
	out = {}
	for key, value in doc.items():
		df = meta.get_field(key)
		if df and hidden(meta, df):
			continue
		if df and df.fieldtype in ("Table", "Table MultiSelect") and isinstance(value, list):
			out[key] = [strip_doc(child) for child in value]
			for child in out[key]:
				for internal in ("parent", "parentfield", "parenttype", "doctype", "owner", "modified_by", "creation", "modified", "docstatus"):
					child.pop(internal, None)
			continue
		out[key] = plain(value)
	return out


def employee_names():
	return dict(frappe.get_all("Employee", fields=["name", "employee_name"], as_list=True))


@frappe.whitelist()
def overview():
	"""Who works here, who is punched in now, who hasn't punched today and what waits for approval."""
	guard()
	now = now_datetime()
	day = getdate(now)
	status_counts = frappe.get_all("Employee", fields=["status", COUNT], group_by="status")
	active = frappe.get_all(
		"Employee",
		filters={"status": "Active"},
		fields=["name", "employee_name", "designation", "department"],
		order_by="employee_name asc",
	)
	punches = frappe.get_all(
		"Employee Checkin",
		filters={"time": [">=", day]},
		fields=["employee", "employee_name", "log_type", "time", "punch_method"],
		order_by="time asc",
	)
	last = {}
	for p in punches:
		last[p.employee] = p
	punched_in = [
		{"employee": p.employee, "employee_name": p.employee_name, "since": plain(p.time), "method": p.punch_method}
		for p in last.values()
		if p.log_type == "IN"
	]
	not_punched = [
		{"employee": e.name, "employee_name": e.employee_name, "designation": e.designation}
		for e in active
		if e.name not in last
	]
	pending = frappe.get_all(
		"Time Change Request",
		filters={"status": "Pending"},
		fields=["name", "employee_name", "request_type", "date"],
		order_by="date asc",
	)
	holiday = holiday_today(day)
	return {
		"as_of": plain(now),
		"today": str(day),
		"shop_closed_today": holiday,
		"employees": {r.status: r.count for r in status_counts},
		"active": len(active),
		"punched_in": punched_in,
		"punched_out": [
			{"employee": p.employee, "employee_name": p.employee_name, "at": plain(p.time)}
			for p in last.values()
			if p.log_type == "OUT"
		],
		"not_punched_today": not_punched,
		"pending_time_changes": len(pending),
		"oldest_pending": plain_row(pending[0]) if pending else None,
	}


def holiday_today(day):
	company = frappe.defaults.get_global_default("company")
	name = company and frappe.db.get_value("Company", company, "default_holiday_list")
	if not name:
		return None
	row = frappe.db.get_value(
		"Holiday", {"parent": name, "holiday_date": day}, ["description", "weekly_off"], as_dict=True
	)
	if not row:
		return None
	return frappe.utils.strip_html(row.description or "") or ("Weekend" if row.weekly_off else "Closed")


@frappe.whitelist()
def employees(search=None, status="Active", department=None, limit=100):
	"""Employees with their job, manager and contacts. status 'All' includes those who left."""
	guard()
	filters = {}
	if status and status != "All":
		filters["status"] = status
	if department:
		filters["department"] = ["like", f"%{department}%"]
	or_filters = None
	if search:
		like = f"%{search}%"
		or_filters = {"employee_name": ["like", like], "name": ["like", like], "designation": ["like", like], "user_id": ["like", like]}
	n = limit_of(limit, 100)
	rows = frappe.get_all(
		"Employee",
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name", "employee_name", "first_name", "last_name", "status", "designation", "department", "branch",
			"reports_to", "user_id", "company_email", "personal_email", "cell_number", "date_of_joining",
			"relieving_date", "employment_type", "holiday_list", "default_shift",
		],
		order_by="employee_name asc",
		limit=n + 1,
	)
	names = employee_names()
	out = []
	for r in rows[:n]:
		row = plain_row(r)
		row["reports_to_name"] = names.get(r.reports_to)
		out.append(row)
	return {"rows": out, "more": len(rows) > n}


@frappe.whitelist()
def hours(from_date=None, to_date=None, employee=None):
	"""Paid hours per employee per day, by the time clock's own rules (the Timeclock Hours report),
	with each employee's totals for the period. Defaults to the last 7 days."""
	guard()
	end = getdate(to_date or today())
	start = getdate(from_date or add_days(end, -6))
	if start > end:
		frappe.throw(_("from_date is after to_date."))
	if (end - start).days > 366:
		frappe.throw(_("Ask for a year or less at a time."))
	days = hour_rows(start, end, employee)
	totals = defaultdict(lambda: {"days": 0, "regular_hours": 0.0, "overtime_hours": 0.0, "pending_overtime": 0.0, "total_hours": 0.0})
	for r in days:
		t = totals[(r["employee"], r["employee_name"])]
		t["days"] += 1
		for key in ("regular_hours", "overtime_hours", "pending_overtime", "total_hours"):
			t[key] = round(t[key] + (r.get(key) or 0), 2)
	return {
		"from_date": str(start),
		"to_date": str(end),
		"days": [plain_row(r) for r in days],
		"totals": [
			{"employee": emp, "employee_name": name, **t}
			for (emp, name), t in sorted(totals.items(), key=lambda kv: kv[0][1] or "")
		],
	}


@frappe.whitelist()
def punches(employee=None, from_date=None, to_date=None, limit=200):
	"""Raw punches (Employee Checkin), newest first. Defaults to the last 7 days."""
	guard()
	end = getdate(to_date or today())
	start = getdate(from_date or add_days(end, -6))
	filters = {"time": ["between", [start, end]]}
	if employee:
		filters["employee"] = employee
	n = limit_of(limit, 200)
	rows = frappe.get_all(
		"Employee Checkin",
		filters=filters,
		fields=["name", "employee", "employee_name", "time", "log_type", "punch_method", "scanned_by", "daily_note"],
		order_by="time desc",
		limit=n + 1,
	)
	return {"from_date": str(start), "to_date": str(end), "rows": [plain_row(r) for r in rows[:n]], "more": len(rows) > n}


@frappe.whitelist()
def time_changes(status=None, employee=None, from_date=None, to_date=None, limit=100):
	"""Time change and overtime requests, newest first. status: Pending, Approved or Rejected."""
	guard()
	filters = {}
	if status:
		filters["status"] = status
	if employee:
		filters["employee"] = employee
	if from_date or to_date:
		filters["date"] = ["between", [getdate(from_date or "2000-01-01"), getdate(to_date or "2100-12-31")]]
	n = limit_of(limit, 100)
	rows = frappe.get_all(
		"Time Change Request",
		filters=filters,
		fields=[
			"name", "employee", "employee_name", "date", "request_type", "status", "log_type", "original_time",
			"requested_time", "extra_hours", "reason", "approver", "decided_by", "decided_on", "creation",
		],
		order_by="date desc, creation desc",
		limit=n + 1,
	)
	return {"rows": [plain_row(r) for r in rows[:n]], "more": len(rows) > n}


@frappe.whitelist()
def doctypes(doctype=None):
	"""Without a doctype: every HR record type query_hr_records can read, with its record count.
	With one: its fields (name, label, type, options)."""
	guard()
	if doctype:
		require_queryable(doctype)
		meta = frappe.get_meta(doctype)
		return {
			"doctype": doctype,
			"is_single": bool(meta.issingle),
			"fields": [
				{"fieldname": df.fieldname, "label": df.label, "fieldtype": df.fieldtype, "options": df.options or None}
				for df in meta.fields
				if df.fieldname and df.fieldtype not in ("Section Break", "Column Break", "Tab Break", "HTML", "Button")
				and not hidden(meta, df)
			],
		}
	names = frappe.get_all(
		"DocType",
		filters={"istable": 0},
		or_filters={"module": ["in", list(HR_MODULES)], "name": ["in", list(EXTRA_DOCTYPES)]},
		fields=["name", "module", "issingle"],
		order_by="name asc",
	)
	out = []
	for d in names:
		if d.issingle and d.name not in SETTINGS_DOCTYPES:
			continue  # desk tools (Employee Attendance Tool, Leave Control Panel) hold no records
		count = None if d.issingle else frappe.db.count(d.name)
		if count == 0:
			continue
		out.append({"doctype": d.name, "module": d.module, "is_single": bool(d.issingle), "count": count})
	return {"doctypes": out}


def clean_filters(doctype, filters, columns):
	if not filters:
		return []
	if isinstance(filters, str):
		filters = frappe.parse_json(filters)
	if isinstance(filters, dict):
		filters = [[key, "=", value] if not isinstance(value, list) else [key, *value] for key, value in filters.items()]
	out = []
	for f in filters:
		if not isinstance(f, (list, tuple)) or len(f) != 3:
			frappe.throw(_("Each filter is [field, operator, value]."))
		field, op, value = f
		op = str(op).lower()
		if field not in columns:
			frappe.throw(_("{0} has no field {1}.").format(doctype, field))
		if op not in OPERATORS:
			frappe.throw(_("Unknown operator {0}.").format(op))
		out.append([doctype, field, op, value])
	return out


@frappe.whitelist()
def records(doctype, filters=None, fields=None, order_by=None, group_by=None, limit=100):
	"""Any HR record type: rows matching filters, or with group_by, the count per value."""
	guard()
	require_queryable(doctype)
	meta = frappe.get_meta(doctype)
	if meta.issingle:
		return {"doctype": doctype, "rows": [strip_doc(frappe.get_cached_doc(doctype).as_dict())], "more": False}
	columns = visible_columns(doctype)
	where = clean_filters(doctype, filters, columns)
	if group_by:
		if group_by not in columns:
			frappe.throw(_("{0} has no field {1}.").format(doctype, group_by))
		groups = frappe.get_all(
			doctype,
			filters=where,
			fields=[group_by, COUNT],
			group_by=group_by,
			limit=MAX_ROWS,
		)
		groups = sorted(({"value": plain(g.get(group_by)), "count": g.count} for g in groups), key=lambda g: -g["count"])
		return {"doctype": doctype, "group_by": group_by, "groups": groups, "total": sum(g["count"] for g in groups)}
	if isinstance(fields, str):
		fields = frappe.parse_json(fields) if fields.strip().startswith("[") else [x.strip() for x in fields.split(",")]
	if fields:
		unknown = [f for f in fields if f not in columns]
		if unknown:
			frappe.throw(_("{0} has no field {1}.").format(doctype, ", ".join(unknown)))
	else:
		listed = [df.fieldname for df in meta.fields if df.in_list_view and df.fieldname in columns]
		fields = ["name", *([meta.title_field] if meta.title_field in columns else []), *listed]
		fields = list(dict.fromkeys(fields + ["modified"]))
	order = "modified desc"
	if order_by:
		parts = str(order_by).split()
		if parts[0] not in columns or len(parts) > 2 or (len(parts) == 2 and parts[1].lower() not in ("asc", "desc")):
			frappe.throw(_("order_by is a field and asc or desc."))
		order = f"`{parts[0]}` {parts[1] if len(parts) == 2 else 'asc'}"
	n = limit_of(limit, 100)
	rows = frappe.get_all(doctype, filters=where, fields=fields, order_by=order, limit=n + 1)
	return {"doctype": doctype, "rows": [plain_row(r) for r in rows[:n]], "more": len(rows) > n}


@frappe.whitelist()
def document(doctype, name):
	"""One HR record in full, with its child tables."""
	guard()
	require_queryable(doctype)
	if not frappe.db.exists(doctype, name):
		frappe.throw(_("{0} {1} not found.").format(doctype, name), frappe.DoesNotExistError)
	return {"doctype": doctype, "name": name, "doc": strip_doc(frappe.get_doc(doctype, name).as_dict())}
