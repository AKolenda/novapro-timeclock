import secrets

import frappe
from frappe.permissions import setup_custom_perms
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

APPROVER_ROLE = "Time Approver"


def setup():
	create_custom_fields(
		{
			"Employee Checkin": [
				{
					"fieldname": "punch_method",
					"label": "Punch Method",
					"fieldtype": "Data",
					"read_only": 1,
					"in_list_view": 1,
					"insert_after": "log_type",
				},
				{
					"fieldname": "client_ip",
					"label": "Client IP",
					"fieldtype": "Data",
					"read_only": 1,
					"insert_after": "punch_method",
				},
				{
					"fieldname": "scanned_by",
					"label": "Badge Scanned By",
					"fieldtype": "Link",
					"options": "User",
					"read_only": 1,
					"insert_after": "client_ip",
				},
				{
					"fieldname": "daily_note",
					"label": "What I worked on",
					"fieldtype": "Small Text",
					"insert_after": "client_ip",
				},
			],
			"Employee": [
				{
					"fieldname": "timeclock_code",
					"label": "Time Clock Badge Code",
					"fieldtype": "Password",
					"description": "Printed as a QR code on the employee's badge. Scanning it on the shop network punches them in or out.",
					"insert_after": "attendance_device_id",
				},
			],
		},
		update=True,
	)

	if not frappe.db.exists("Role", APPROVER_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": APPROVER_ROLE, "desk_access": 1}).insert(
			ignore_permissions=True
		)

	# Staff may add punches but not edit them afterwards (stock Frappe HR lets them change the time).
	setup_custom_perms("Employee Checkin")
	for name in frappe.get_all(
		"Custom DocPerm", filters={"parent": "Employee Checkin", "role": "Employee"}, pluck="name"
	):
		frappe.db.set_value("Custom DocPerm", name, {"write": 0, "delete": 0, "cancel": 0, "amend": 0})
	# The approver reads every punch (for the Timeclock Hours report) but doesn't edit them directly.
	if not frappe.db.exists("Custom DocPerm", {"parent": "Employee Checkin", "role": APPROVER_ROLE}):
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Employee Checkin",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": APPROVER_ROLE,
				"permlevel": 0,
				"read": 1,
				"report": 1,
				"export": 1,
				"print": 1,
			}
		).insert(ignore_permissions=True)
	frappe.clear_cache(doctype="Employee Checkin")

	settings = frappe.get_single("Timeclock Settings")
	defaults = {
		"shift_start": "07:00:00",
		"shift_end": "15:30:00",
		"start_buffer_minutes": 5,
		"overtime_grace_minutes": 5,
	}
	changed = False
	for field, value in defaults.items():
		if not settings.get(field):
			settings.set(field, value)
			changed = True
	if not settings.qr_token:
		settings.qr_token = secrets.token_urlsafe(18)
		changed = True
	if changed:
		settings.flags.ignore_permissions = True
		settings.save()
