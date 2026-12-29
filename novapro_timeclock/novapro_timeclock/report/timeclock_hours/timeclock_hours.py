from collections import defaultdict
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, get_datetime, getdate, today

from novapro_timeclock.api import settings, shift_bounds


def execute(filters=None):
	filters = frappe._dict(filters or {})
	from_date = getdate(filters.from_date or add_days(today(), -6))
	to_date = getdate(filters.to_date or today())
	return columns(), rows(from_date, to_date, filters.employee)


def columns():
	return [
		{"fieldname": "date", "label": _("Date"), "fieldtype": "Date", "width": 100},
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("Name"), "fieldtype": "Data", "width": 170},
		{"fieldname": "punch_in", "label": _("In"), "fieldtype": "Data", "width": 80},
		{"fieldname": "punch_out", "label": _("Out"), "fieldtype": "Data", "width": 80},
		{"fieldname": "paid_from", "label": _("Paid From"), "fieldtype": "Data", "width": 90},
		{"fieldname": "paid_to", "label": _("Paid To"), "fieldtype": "Data", "width": 90},
		{"fieldname": "regular_hours", "label": _("Regular Hrs"), "fieldtype": "Float", "precision": 2, "width": 100},
		{"fieldname": "overtime_hours", "label": _("Approved OT Hrs"), "fieldtype": "Float", "precision": 2, "width": 120},
		{"fieldname": "pending_overtime", "label": _("OT Awaiting Approval"), "fieldtype": "Float", "precision": 2, "width": 140},
		{"fieldname": "total_hours", "label": _("Paid Hrs"), "fieldtype": "Float", "precision": 2, "width": 90},
		{"fieldname": "method", "label": _("Punched By"), "fieldtype": "Data", "width": 110},
		{"fieldname": "note", "label": _("What They Worked On"), "fieldtype": "Small Text", "width": 320},
	]


def clock(dt):
	return dt.strftime("%I:%M %p").lstrip("0").lower() if dt else None


def hours(delta):
	return round(max(delta.total_seconds(), 0) / 3600, 2)


def _overtime_requests(from_date, to_date, employee_filter):
	overtime = {}
	for r in frappe.get_all(
		"Time Change Request",
		filters={
			"request_type": "Overtime",
			"date": ["between", [from_date, to_date]],
			"status": ["!=", "Rejected"],
			**employee_filter,
		},
		fields=["employee", "date", "status", "requested_time"],
	):
		overtime[(r.employee, getdate(r.date))] = r
	return overtime


def rows(from_date, to_date, employee=None):
	s = settings()
	buffer = timedelta(minutes=s.start_buffer_minutes or 0)
	grace = timedelta(minutes=s.overtime_grace_minutes or 0)

	employee_filter = {"employee": employee} if employee else {}
	punches = frappe.get_all(
		"Employee Checkin",
		filters={"time": ["between", [from_date, to_date]], **employee_filter},
		fields=["employee", "employee_name", "log_type", "time", "punch_method", "daily_note"],
		order_by="time asc",
	)
	days = defaultdict(list)
	for p in punches:
		days[(p.employee, getdate(p.time))].append(p)

	overtime = None
	out = []
	for (emp, day), logs in sorted(days.items(), key=lambda kv: (kv[0][1], logs_name(kv[1]))):
		start, end = shift_bounds(day, s)
		ins = [get_datetime(p.time) for p in logs if p.log_type == "IN"]
		outs = [get_datetime(p.time) for p in logs if p.log_type == "OUT"]
		first_in = min(ins) if ins else None
		last_out = max(outs) if outs else None
		row = {
			"date": day,
			"employee": emp,
			"employee_name": logs[0].employee_name,
			"punch_in": clock(first_in),
			"punch_out": clock(last_out),
			"method": ", ".join(sorted({p.punch_method for p in logs if p.punch_method})),
			"note": "\n".join(p.daily_note for p in logs if p.daily_note),
			"regular_hours": 0,
			"overtime_hours": 0,
			"pending_overtime": 0,
		}
		worked = paid_stretches(logs, start, end, buffer)
		if worked:
			row["paid_from"], row["paid_to"] = clock(worked[0][0]), clock(worked[-1][1])
			row["regular_hours"] = round(sum(hours(b - a) for a, b in worked), 2)
		if last_out and last_out > end + grace:
			if overtime is None:
				overtime = _overtime_requests(from_date, to_date, employee_filter)
			req = overtime.get((emp, day))
			if req and req.status == "Approved":
				row["overtime_hours"] = hours(get_datetime(req.requested_time) - end)
			else:
				row["pending_overtime"] = hours(last_out - end)
		row["total_hours"] = round(row["regular_hours"] + row["overtime_hours"], 2)
		out.append(row)
	return out


def paid_stretches(logs, start, end, buffer):
	"""Paid (from, to) stretches for one day: each IN to the next OUT, so a lunch punched out
	and back in isn't paid. Paid time starts `buffer` after the day's first punch-in and is
	kept inside the shift; time past the shift end is overtime, handled separately."""
	stretches, opened, first = [], None, True
	for p in logs:
		t = get_datetime(p.time)
		if p.log_type == "IN" and opened is None:
			opened = t + buffer if first else t
			first = False
		elif p.log_type == "OUT" and opened is not None:
			a, b = max(opened, start), min(t, end)
			if b > a:
				stretches.append((a, b))
			opened = None
	return stretches


def logs_name(logs):
	return logs[0].employee_name or ""
