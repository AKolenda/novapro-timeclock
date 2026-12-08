"""Daily copy of the shop's closures from the ERP calendar into the company Holiday List.

The ERP calendar is the source of truth: a day is a closure when it has a row in its
`holidays` table (holidays deleted there are work days). Weekends stay off. Connection
details live in site config under `novapro_calendar_db`: host, port, database, user, password.
"""

from datetime import date, timedelta

import frappe
from frappe.utils import getdate, today

CLOSURE_SUFFIX = " (shop closed)"


def sync_holidays():
	conf = frappe.conf.get("novapro_calendar_db")
	if not conf:
		return
	try:
		_sync(conf)
	except Exception:
		frappe.log_error(title="NovaPro holiday sync failed")


def _sync(conf):
	this_year = getdate(today()).year
	window_start, window_end = date(this_year, 1, 1), date(this_year + 1, 12, 31)
	closures = fetch_closures(conf, window_start, window_end)

	for name in set(frappe.get_all("Company", pluck="default_holiday_list")) - {None}:
		hl = frappe.get_doc("Holiday List", name)
		before = {(str(h.holiday_date), h.description, h.weekly_off) for h in hl.holidays}
		extend_to(hl, window_end)
		weekend = {getdate(h.holiday_date) for h in hl.holidays if h.weekly_off}
		hl.holidays = [
			h for h in hl.holidays if h.weekly_off or getdate(h.holiday_date) < window_start
		]
		for day, label in sorted(closures.items()):
			if day not in weekend and getdate(hl.from_date) <= day <= getdate(hl.to_date):
				hl.append("holidays", {"holiday_date": day, "description": label + CLOSURE_SUFFIX, "weekly_off": 0})
		after = {(str(h.holiday_date), h.description, h.weekly_off) for h in hl.holidays}
		if after != before:
			hl.flags.ignore_permissions = True
			hl.save()
	frappe.db.commit()


def fetch_closures(conf, start, end):
	"""{date: name} for every closed day between start and end in the ERP calendar."""
	import pymysql

	conn = pymysql.connect(
		host=conf["host"],
		port=int(conf.get("port") or 3306),
		user=conf["user"],
		password=conf["password"],
		database=conf["database"],
		connect_timeout=10,
		charset="utf8mb4",
	)
	try:
		with conn.cursor() as cur:
			cur.execute(
				"""select h.start_date, h.end_date,
					coalesce((select f.name from holiday_feed f where f.observed_date = h.start_date limit 1), h.name)
				from holidays h where h.end_date >= %s and h.start_date <= %s""",
				(start, end),
			)
			rows = cur.fetchall()
	finally:
		conn.close()

	closures = {}
	for first, last, name in rows:
		day = max(getdate(first), start)
		while day <= min(getdate(last), end):
			closures[day] = name
			day += timedelta(days=1)
	return closures


def extend_to(hl, end):
	"""Grow the list to `end`, adding Saturdays and Sundays as weekly offs."""
	current = getdate(hl.to_date)
	if current >= end:
		return
	day = current + timedelta(days=1)
	while day <= end:
		if day.weekday() in (5, 6):
			hl.append("holidays", {"holiday_date": day, "description": day.strftime("%A"), "weekly_off": 1})
		day += timedelta(days=1)
	hl.to_date = end
