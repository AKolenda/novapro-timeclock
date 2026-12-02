import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime, getdate, now_datetime

from novapro_timeclock.api import notify, punch_method, settings, shift_bounds
from novapro_timeclock.overrides import is_manager


class TimeChangeRequest(Document):
	def validate(self):
		approver = is_manager()
		if self.is_new():
			self.approver = settings().approver
			if not approver:
				self.status = "Pending"
				own = frappe.db.get_value("Employee", {"user_id": frappe.session.user})
				if self.employee != own:
					frappe.throw(_("You can only request changes to your own time."))
		else:
			before = self.get_doc_before_save()
			if not approver and (before.status != "Pending" or self.status != before.status):
				frappe.throw(_("Only the approver can approve, reject or change a decided request."))

		if self.request_type == "Overtime":
			_start, end = shift_bounds(self.date)
			self.original_time = end
			self.extra_hours = max(0, (get_datetime(self.requested_time) - end).total_seconds() / 3600)
		elif self.is_new() and not self.checkin:
			self.link_punch()

		if getdate(self.requested_time) != getdate(self.date):
			frappe.throw(_("The requested time must be on {0}.").format(frappe.format(self.date, "Date")))

		if self.has_value_changed("status") and self.status in ("Approved", "Rejected"):
			self.decided_by = frappe.session.user
			self.decided_on = now_datetime()

	def link_punch(self):
		"""Attach the punch this correction changes: the day's first IN or last OUT."""
		punch = frappe.get_all(
			"Employee Checkin",
			filters={
				"employee": self.employee,
				"log_type": self.log_type,
				"time": ["between", [self.date, self.date]],
			},
			fields=["name", "time"],
			order_by="time asc" if self.log_type == "IN" else "time desc",
			limit=1,
		)
		if punch:
			self.checkin = punch[0].name
			self.original_time = punch[0].time

	def after_insert(self):
		if self.status == "Pending":
			kind = _("overtime") if self.request_type == "Overtime" else _("a time change")
			notify(
				self.approver,
				_("{0} requested {1} for {2}.").format(
					self.employee_name, kind, frappe.format(self.date, "Date")
				),
				self.doctype,
				self.name,
			)

	def on_update(self):
		if not self.has_value_changed("status") or self.status == "Pending":
			return
		if self.status == "Approved" and self.request_type == "Time Correction":
			self.apply_correction()
		user = frappe.db.get_value("Employee", self.employee, "user_id")
		notify(
			user,
			_("Your {0} request for {1} was {2}.").format(
				_("overtime") if self.request_type == "Overtime" else _("time change"),
				frappe.format(self.date, "Date"),
				_(self.status.lower()),
			),
		)

	def apply_correction(self):
		if self.checkin and frappe.db.exists("Employee Checkin", self.checkin):
			frappe.db.set_value("Employee Checkin", self.checkin, "time", self.requested_time)
			return
		doc = frappe.new_doc("Employee Checkin")
		doc.update({"employee": self.employee, "log_type": self.log_type, "time": self.requested_time})
		with punch_method("Approved correction"):
			doc.insert(ignore_permissions=True)
		self.db_set("checkin", doc.name)
