import secrets

import frappe
from frappe.permissions import setup_custom_perms
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

APPROVER_ROLE = "Time Approver"
ERP_ROLE = "NovaPro ERP"
APPROVALS_PAGE = "time-approvals"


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

	for role, desk in ((APPROVER_ROLE, 1), (ERP_ROLE, 0)):
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": desk}).insert(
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

	setup_navigation()


def setup_navigation():
	"""Put Time Approvals where the approver looks: right under Home in the HR Setup sidebar,
	and on the desk home's apps screen. Never fails a migrate over navigation."""
	try:
		add_to_hr_sidebar()
	except Exception:
		frappe.log_error(title="NovaPro: Time Approvals sidebar entry")
	try:
		add_desktop_icon()
	except Exception:
		frappe.log_error(title="NovaPro: Time Approvals desk icon")


def add_to_hr_sidebar():
	from frappe.desk.doctype.custom_sidebar.custom_sidebar import SITE_LAYER, get_customization
	from frappe.desk.doctype.sidebar.sidebar import item_key

	item = {
		"type": "Link",
		"label": "Time Approvals",
		"link_type": "Page",
		"link_to": APPROVALS_PAGE,
		"icon": "clock",
		"added": 1,
	}
	home = {"type": "Link", "link_type": "Workspace", "link_to": "HR Setup"}
	existing = get_customization("HR Setup", None)
	doc = (
		frappe.get_doc("Custom Sidebar", existing.name)
		if existing
		else frappe.new_doc("Custom Sidebar").update({"module": "HR Setup", "user": SITE_LAYER})
	)
	if any(item_key(row) == item_key(item) for row in doc.sidebar_items):
		return
	rows = [row.as_dict() for row in doc.sidebar_items]
	at = next((i + 1 for i, row in enumerate(rows) if item_key(row) == item_key(home)), None)
	if at is None:
		# A site layer naming only the new row would leave it after the app's items; naming Home
		# first puts it second, and every item the layer doesn't name keeps its place after.
		rows.insert(0, home)
		at = 1
	rows.insert(at, item)
	doc.set("sidebar_items", [])
	for row in rows:
		doc.append("sidebar_items", {k: v for k, v in row.items() if k not in ("name", "idx", "parent", "parentfield", "parenttype", "doctype")})
	doc.save(ignore_permissions=True)


ICON_FILE = "time-approvals-icon.svg"
ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#2e2e36"/><circle cx="32" cy="33" r="17" fill="none" stroke="#e2ae52" stroke-width="5"/><path d="M32 23v11l7 5" fill="none" stroke="#e2ae52" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/></svg>"""


def icon_url():
	"""A public file, so the desk can show it without an asset build."""
	url = f"/files/{ICON_FILE}"
	if not frappe.db.exists("File", {"file_url": url}):
		frappe.get_doc(
			{"doctype": "File", "file_name": ICON_FILE, "is_private": 0, "content": ICON_SVG.encode()}
		).insert(ignore_permissions=True)
	return url


def add_desktop_icon():
	"""The apps screen shows Time Approvals from hooks.add_to_apps_screen; its logo is this file.
	A Desktop Icon row from an earlier version did nothing there, so it goes."""
	icon_url()
	if frappe.db.exists("Desktop Icon", "Time Approvals"):
		frappe.delete_doc("Desktop Icon", "Time Approvals", ignore_permissions=True, force=True)
