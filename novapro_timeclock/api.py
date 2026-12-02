import hmac
import ipaddress
from contextlib import contextmanager
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils import get_datetime, getdate, now_datetime, to_timedelta



def settings():
	return frappe.get_cached_doc("Timeclock Settings")


def shift_bounds(day, s=None):
	"""Shift start and end on `day` as datetimes."""
	s = s or settings()
	base = datetime.combine(getdate(day), datetime.min.time())
	return base + to_timedelta(s.shift_start), base + to_timedelta(s.shift_end)


@contextmanager
def punch_method(method):
	frappe.local.novapro_punch_method = method
	try:
		yield
	finally:
		frappe.local.novapro_punch_method = None


def session_employee():
	employee = frappe.db.get_value(
		"Employee", {"user_id": frappe.session.user, "status": "Active"}, ["name", "employee_name"], as_dict=True
	)
	if not employee:
		frappe.throw(_("Your login isn't linked to an active employee."))
	return employee


def next_log_type(employee):
	"""OUT if the employee's last punch today was IN, otherwise IN."""
	last = frappe.get_all(
		"Employee Checkin",
		filters={"employee": employee, "time": [">=", getdate()]},
		fields=["log_type"],
		order_by="time desc",
		limit=1,
	)
	return "OUT" if last and last[0].log_type == "IN" else "IN"


def on_shop_network():
	ip = getattr(frappe.local, "request_ip", None)
	try:
		addr = ipaddress.ip_address(ip)
	except ValueError:
		return False
	for line in (settings().shop_networks or "").splitlines():
		line = line.split("#", 1)[0].strip()
		if not line:
			continue
		try:
			if addr in ipaddress.ip_network(line, strict=False):
				return True
		except ValueError:
			continue
	return False


def qr_problem(token):
	"""Why a QR punch can't be accepted right now, or None if it can."""
	expected = settings().qr_token or ""
	if not token or not expected or not hmac.compare_digest(str(token), expected):
		return _("This isn't the shop's time clock QR code.")
	if not on_shop_network():
		return _("QR punches only work on the shop's network. Connect to the shop Wi-Fi and scan again.")
	return None


@frappe.whitelist()
def qr_status(token):
	employee = session_employee()
	return {
		"employee_name": employee.employee_name,
		"next_log_type": next_log_type(employee.name),
		"problem": qr_problem(token),
		"server_time": now_datetime(),
	}


@frappe.whitelist(methods=["POST"])
def qr_punch(token, note=None):
	problem = qr_problem(token)
	if problem:
		frappe.throw(problem)
	employee = session_employee()
	log_type = next_log_type(employee.name)
	doc = frappe.new_doc("Employee Checkin")
	doc.update(
		{
			"employee": employee.name,
			"log_type": log_type,
			"time": now_datetime(),
			"daily_note": (note or "").strip() if log_type == "OUT" else None,
		}
	)
	with punch_method("Shop QR"):
		doc.insert(ignore_permissions=True)
	return {"name": doc.name, "log_type": log_type, "time": doc.time}


def flag_overtime(doc, method=None):
	"""A punch-out past shift end + grace asks the approver to approve the extra time."""
	if doc.log_type != "OUT":
		return
	s = settings()
	_start, end = shift_bounds(doc.time, s)
	out = get_datetime(doc.time)
	if out <= end + timedelta(minutes=s.overtime_grace_minutes or 0):
		return
	day = getdate(doc.time)
	existing = frappe.db.get_value(
		"Time Change Request",
		{"employee": doc.employee, "date": day, "request_type": "Overtime", "status": "Pending"},
	)
	if existing:
		req = frappe.get_doc("Time Change Request", existing)
		req.checkin = doc.name
		req.requested_time = out
		if doc.daily_note:
			req.reason = doc.daily_note
		req.flags.ignore_permissions = True
		req.save()
		return
	if frappe.db.exists(
		"Time Change Request",
		{"employee": doc.employee, "date": day, "request_type": "Overtime", "status": "Approved"},
	):
		return
	frappe.get_doc(
		{
			"doctype": "Time Change Request",
			"employee": doc.employee,
			"date": day,
			"request_type": "Overtime",
			"log_type": "OUT",
			"checkin": doc.name,
			"original_time": end,
			"requested_time": out,
			"reason": doc.daily_note,
		}
	).insert(ignore_permissions=True)


def notify(to_user, message, doctype=None, name=None):
	if not to_user or to_user == frappe.session.user:
		return
	frappe.get_doc(
		{
			"doctype": "PWA Notification",
			"to_user": to_user,
			"from_user": frappe.session.user,
			"message": message,
		}
	).insert(ignore_permissions=True)
	if doctype and name:
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": to_user,
				"from_user": frappe.session.user,
				"type": "Alert",
				"document_type": doctype,
				"document_name": name,
				"subject": message,
			}
		).insert(ignore_permissions=True)

