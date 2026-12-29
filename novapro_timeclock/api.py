import hmac
import ipaddress
from contextlib import contextmanager
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils.password import get_decrypted_password
from frappe.utils import add_days, cint, flt, get_datetime, get_last_day, getdate, now_datetime, to_timedelta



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
			"daily_note": (note or "").strip() or None,
		}
	)
	with punch_method("Shop QR"):
		doc.insert(ignore_permissions=True)
	return {"name": doc.name, "log_type": log_type, "time": doc.time}


@frappe.whitelist()
def my_punches(days=14, day=None):
	"""The signed-in employee's punches for the last `days` days (or just `day`), newest first,
	each with its latest time correction request (if any)."""
	employee = session_employee()
	if day:
		time_filter = ["between", [getdate(day), getdate(day)]]
	else:
		time_filter = [">=", add_days(getdate(), -(min(max(cint(days), 1), 62) - 1))]
	punches = frappe.get_all(
		"Employee Checkin",
		filters={"employee": employee.name, "time": time_filter},
		fields=["name", "log_type", "time", "daily_note", "punch_method"],
		order_by="time desc",
	)
	if not punches:
		return punches

	changes = {}
	for r in frappe.get_all(
		"Time Change Request",
		filters={
			"employee": employee.name,
			"request_type": "Time Correction",
			"checkin": ["in", [p.name for p in punches]],
		},
		fields=["name", "checkin", "requested_time", "status"],
		order_by="creation desc",
	):
		changes.setdefault(r.checkin, r)
	for p in punches:
		p.change = changes.get(p.name)
	return punches


@frappe.whitelist()
def my_hours(month=None):
	"""Paid hours per day for the signed-in employee in the month containing `month`, worked out
	the same way as the Timeclock Hours report."""
	from novapro_timeclock.novapro_timeclock.report.timeclock_hours.timeclock_hours import rows

	employee = session_employee()
	first = getdate(month or getdate()).replace(day=1)
	last = get_last_day(first)
	days = {}
	for r in rows(first, last, employee.name):
		days[str(r["date"])] = {
			"regular": flt(r["regular_hours"], 2),
			"overtime": flt(r["overtime_hours"], 2),
			"pending_overtime": flt(r["pending_overtime"], 2),
			"total": flt(r["total_hours"], 2),
		}
	return {
		"month": str(first),
		"days": days,
		"regular": flt(sum(d["regular"] for d in days.values()), 2),
		"overtime": flt(sum(d["overtime"] for d in days.values()), 2),
		"pending_overtime": flt(sum(d["pending_overtime"] for d in days.values()), 2),
		"total": flt(sum(d["total"] for d in days.values()), 2),
	}


@frappe.whitelist(methods=["POST"])
def update_punch(checkin, note=None, new_time=None, reason=None):
	"""Save the note on one of your own punches right away, and send a time change to the approver."""
	employee = session_employee()
	punch = frappe.db.get_value(
		"Employee Checkin", checkin, ["name", "employee", "log_type", "time", "daily_note"], as_dict=True
	)
	if not punch or punch.employee != employee.name:
		frappe.throw(_("You can only change your own punches."), frappe.PermissionError)

	result = {"note_saved": False, "request": None}
	if note is not None:
		note = note.strip() or None
		if note != (punch.daily_note or None):
			frappe.db.set_value("Employee Checkin", punch.name, "daily_note", note)
			result["note_saved"] = True

	if new_time:
		requested = get_datetime(new_time).replace(second=0, microsecond=0)
		if requested != get_datetime(punch.time).replace(second=0, microsecond=0):
			reason = (reason or "").strip()
			if not reason:
				frappe.throw(_("Say why the time should change, so Mark can approve it."))
			pending = frappe.db.get_value(
				"Time Change Request", {"checkin": punch.name, "status": "Pending"}
			)
			if pending:
				req = frappe.get_doc("Time Change Request", pending)
				req.requested_time = requested
				req.reason = reason
				req.save(ignore_permissions=True)
			else:
				req = frappe.get_doc(
					{
						"doctype": "Time Change Request",
						"employee": employee.name,
						"date": getdate(punch.time),
						"request_type": "Time Correction",
						"log_type": punch.log_type,
						"checkin": punch.name,
						"original_time": punch.time,
						"requested_time": requested,
						"reason": reason,
					}
				).insert(ignore_permissions=True)
			result["request"] = req.name
	return result


def badge_digits(code):
	"""A badge code without its optional "Npro" prefix: the shop's existing time cards carry
	just the digits (2637), the printed badges the full code (Npro2637)."""
	code = (code or "").strip().lower()
	return code[4:] if code.startswith("npro") else code


def badge_employee(code):
	"""The active employee whose Time Clock Badge Code matches `code`, or None."""
	code = badge_digits(code)
	if not code:
		return None
	for e in frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "employee_name"]):
		stored = badge_digits(get_decrypted_password("Employee", e.name, "timeclock_code", raise_exception=False))
		if stored and hmac.compare_digest(stored, code):
			return e
	return None


BADGE_NETWORK_PROBLEM = "Badge punches only work on the shop's network. Connect to the shop Wi-Fi and scan again."
BADGE_UNKNOWN = "That badge isn't registered. Ask Mark to set it up."


@frappe.whitelist()
@rate_limit(limit=30, seconds=60)
def badge_status(code):
	employee = badge_employee(code)
	if not employee:
		return {"problem": _(BADGE_UNKNOWN)}
	return {
		"employee_name": employee.employee_name,
		"next_log_type": next_log_type(employee.name),
		"problem": None if on_shop_network() else _(BADGE_NETWORK_PROBLEM),
	}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=60)
def badge_punch(code, note=None):
	employee = badge_employee(code)
	if not employee:
		frappe.throw(_(BADGE_UNKNOWN))
	if not on_shop_network():
		frappe.throw(_(BADGE_NETWORK_PROBLEM))
	log_type = next_log_type(employee.name)
	doc = frappe.new_doc("Employee Checkin")
	doc.update(
		{
			"employee": employee.name,
			"log_type": log_type,
			"time": now_datetime(),
			"daily_note": (note or "").strip() or None,
			"scanned_by": frappe.session.user,
		}
	)
	with punch_method("Badge QR"):
		doc.insert(ignore_permissions=True)
	return {"employee_name": employee.employee_name, "log_type": log_type, "time": doc.time}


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

