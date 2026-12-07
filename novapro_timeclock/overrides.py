import frappe
from frappe.utils import now_datetime
from hrms.hr.doctype.employee_checkin.employee_checkin import EmployeeCheckin

# Roles allowed to enter or edit punches at any time; everyone else punches at server time.
MANAGER_ROLES = {"System Manager", "HR Manager", "HR User", "Time Approver"}
TRUSTED_METHODS = {"Shop QR", "Badge QR", "Approved correction"}


def trusted_method():
	"""Punch method set by this app's own server code (QR punch or approved correction).
	Kept on frappe.local, which no API payload can reach."""
	return getattr(frappe.local, "novapro_punch_method", None)


def is_manager(user=None):
	return bool(MANAGER_ROLES & set(frappe.get_roles(user)))


class NovaProEmployeeCheckin(EmployeeCheckin):
	"""Employee Checkin with NovaPro time clock rules:
	- staff punches always use the server's clock, not the phone's;
	- a shop QR punch (verified in api.qr_punch) or a manager-approved correction
	  stands in for the phone location."""

	def validate(self):
		if self.is_new():
			method = trusted_method()
			if not method and not is_manager():
				self.time = now_datetime()
			self.punch_method = method or ("Location" if (self.latitude or self.longitude) else "Manual")
			if getattr(frappe.local, "request_ip", None):
				self.client_ip = frappe.local.request_ip
		super().validate()

	def validate_distance_from_shift_location(self):
		if trusted_method() or self.punch_method in TRUSTED_METHODS:
			return
		super().validate_distance_from_shift_location()
