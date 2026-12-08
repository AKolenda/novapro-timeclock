"""The Time Approvals desk page: time change and overtime requests waiting for the approver."""

import frappe
from frappe import _
from frappe.utils import add_days, get_datetime, today

from novapro_timeclock.api import settings, shift_bounds
from novapro_timeclock.overrides import is_manager

FIELDS = [
	"name", "employee", "employee_name", "date", "request_type", "status", "log_type", "checkin",
	"original_time", "requested_time", "extra_hours", "reason", "decided_by", "decided_on", "creation",
]


def can_approve():
	return is_manager()


def require_approver():
	if not is_manager():
		frappe.throw(_("Only the time approver can see this page."), frappe.PermissionError)


def clock(value):
	return get_datetime(value).strftime("%I:%M %p").lstrip("0").lower() if value else None


def shape(row, names):
	row = frappe._dict(row)
	shift_end = None
	if row.request_type == "Overtime":
		shift_end = clock(shift_bounds(row.date)[1])
	return {
		**{key: (str(value) if value is not None and key in ("date", "original_time", "requested_time", "decided_on", "creation") else value) for key, value in row.items()},
		"original_clock": clock(row.original_time),
		"requested_clock": clock(row.requested_time),
		"shift_end_clock": shift_end,
		"decided_by_name": names.get(row.decided_by) if row.decided_by else None,
	}


@frappe.whitelist()
def board(days=14):
	"""Pending requests, oldest first, and the ones decided in the last `days` days."""
	require_approver()
	pending = frappe.get_all(
		"Time Change Request", filters={"status": "Pending"}, fields=FIELDS, order_by="date asc, creation asc"
	)
	decided = frappe.get_all(
		"Time Change Request",
		filters={"status": ["in", ["Approved", "Rejected"]], "decided_on": [">=", add_days(today(), -int(days))]},
		fields=FIELDS,
		order_by="decided_on desc",
		limit=50,
	)
	users = {r.decided_by for r in decided if r.decided_by}
	names = dict(frappe.get_all("User", filters={"name": ["in", list(users)]}, fields=["name", "full_name"], as_list=True)) if users else {}
	return {
		"pending": [shape(r, names) for r in pending],
		"decided": [shape(r, names) for r in decided],
		"approver": settings().approver,
	}


@frappe.whitelist(methods=["POST"])
def decide(name, status):
	"""Approve or reject one request through the document, so its rules and notifications run."""
	require_approver()
	if status not in ("Approved", "Rejected"):
		frappe.throw(_("Approve or reject."))
	doc = frappe.get_doc("Time Change Request", name)
	if doc.status != "Pending":
		frappe.throw(_("{0}'s request was already {1}.").format(doc.employee_name, _(doc.status.lower())))
	doc.status = status
	doc.save()
	return {"name": doc.name, "status": doc.status}
