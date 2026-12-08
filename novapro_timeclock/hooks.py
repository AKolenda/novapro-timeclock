app_name = "novapro_timeclock"
app_title = "NovaPro Timeclock"
app_publisher = "Nova Pro Machining"
app_description = "Shop time clock rules for Frappe HR"
app_email = "andrija@novapromachining.com"
app_license = "mit"

required_apps = ["hrms"]

after_install = "novapro_timeclock.install.setup"
after_migrate = "novapro_timeclock.install.setup"

override_doctype_class = {
	"Employee Checkin": "novapro_timeclock.overrides.NovaProEmployeeCheckin",
}

doc_events = {
	"Employee Checkin": {
		"after_insert": "novapro_timeclock.api.flag_overtime",
	},
}

scheduler_events = {"daily": ["novapro_timeclock.holidays.sync_holidays"]}

# The desk home's apps screen: Time Approvals for whoever approves time.
add_to_apps_screen = [
	{
		"name": "novapro_timeclock",
		"logo": "/files/time-approvals-icon.svg",
		"title": "Time Approvals",
		"route": "/desk/time-approvals",
		"has_permission": "novapro_timeclock.approvals.can_approve",
	}
]
