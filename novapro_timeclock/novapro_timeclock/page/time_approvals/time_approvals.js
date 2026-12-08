frappe.pages["time-approvals"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Time Approvals"),
		single_column: true,
	});
	page.set_secondary_action(__("Refresh"), () => board.load(), "refresh");
	page.add_menu_item(__("Hours report"), () => frappe.set_route("query-report", "Timeclock Hours"));
	page.add_menu_item(__("All requests"), () => frappe.set_route("List", "Time Change Request"));
	const board = new TimeApprovals(page);
	wrapper.time_approvals = board;
	board.load();
	// Keep the list current while it's open: a new request or a decision made elsewhere shows up.
	frappe.realtime.on("list_update", (data) => {
		if (data && data.doctype === "Time Change Request" && frappe.get_route_str() === "time-approvals") board.load();
	});
	setInterval(() => {
		if (frappe.get_route_str() === "time-approvals" && !document.hidden) board.load();
	}, 60000);
};

frappe.pages["time-approvals"].on_page_show = function (wrapper) {
	wrapper.time_approvals && wrapper.time_approvals.load();
};

class TimeApprovals {
	constructor(page) {
		this.page = page;
		this.$body = $(`<div class="time-approvals"></div>`).appendTo(page.main);
		this.busy = new Set();
		frappe.dom.set_style(STYLE, "time-approvals-style");
	}

	load() {
		return frappe
			.call({ method: "novapro_timeclock.approvals.board", args: { days: 14 } })
			.then((r) => this.render(r.message || { pending: [], decided: [] }));
	}

	render({ pending, decided }) {
		const count = pending.length;
		this.page.set_indicator(
			count ? __("{0} waiting", [count]) : __("All caught up"),
			count ? "orange" : "green"
		);
		this.$body.html(`
			<div class="ta-section-title">${__("Waiting for you")}</div>
			${count ? pending.map((r) => this.card(r)).join("") : `<div class="ta-empty">${__("No time changes are waiting for approval.")}</div>`}
			<div class="ta-section-title ta-decided-title">${__("Decided in the last 14 days")}</div>
			${decided.length ? `<div class="ta-decided">${decided.map((r) => this.decidedRow(r)).join("")}</div>` : `<div class="ta-empty">${__("Nothing decided yet.")}</div>`}
		`);
		this.$body.find("[data-decide]").on("click", (e) => {
			const $b = $(e.currentTarget);
			this.decide($b.attr("data-name"), $b.attr("data-decide"), $b.closest(".ta-card"));
		});
	}

	change(r) {
		const day = frappe.datetime.str_to_user(r.date);
		if (r.request_type === "Overtime") {
			return {
				kind: __("Overtime"),
				what: __("Worked until {0}, past the {1} shift end", [`<b>${r.requested_clock}</b>`, r.shift_end_clock]),
				extra: r.extra_hours ? __("+{0} h", [format_number(r.extra_hours, null, 2)]) : "",
				day,
			};
		}
		const punch = r.log_type === "IN" ? __("Punch in") : __("Punch out");
		const what = r.original_clock
			? `${punch}: <s>${r.original_clock}</s> → <b>${r.requested_clock}</b>`
			: `${__("Missed punch")} (${punch.toLowerCase()}) → <b>${r.requested_clock}</b>`;
		return { kind: __("Time change"), what, extra: "", day };
	}

	card(r) {
		const c = this.change(r);
		const reason = r.reason ? `<div class="ta-reason">“${frappe.utils.escape_html(r.reason)}”</div>` : "";
		return `
			<div class="ta-card" data-name="${r.name}">
				<div class="ta-main">
					<div class="ta-head">
						<span class="ta-name">${frappe.utils.escape_html(r.employee_name || r.employee)}</span>
						<span class="ta-kind ${r.request_type === "Overtime" ? "ta-ot" : ""}">${c.kind}</span>
						<span class="ta-day">${c.day}</span>
					</div>
					<div class="ta-what">${c.what} ${c.extra ? `<span class="ta-extra">${c.extra}</span>` : ""}</div>
					${reason}
				</div>
				<div class="ta-actions">
					<button class="btn btn-primary btn-sm" data-decide="Approved" data-name="${r.name}">${__("Approve")}</button>
					<button class="btn btn-default btn-sm" data-decide="Rejected" data-name="${r.name}">${__("Reject")}</button>
					<a class="ta-open" href="/desk/time-change-request/${encodeURIComponent(r.name)}">${__("Open")}</a>
				</div>
			</div>`;
	}

	decidedRow(r) {
		const c = this.change(r);
		const tone = r.status === "Approved" ? "green" : "red";
		return `
			<a class="ta-row" href="/desk/time-change-request/${encodeURIComponent(r.name)}">
				<span class="indicator-pill ${tone} ta-status">${__(r.status)}</span>
				<span class="ta-row-name">${frappe.utils.escape_html(r.employee_name || r.employee)}</span>
				<span class="ta-row-what">${c.day} · ${c.what}</span>
				<span class="ta-row-by">${frappe.utils.escape_html(r.decided_by_name || r.decided_by || "")}</span>
			</a>`;
	}

	decide(name, status, $card) {
		if (this.busy.has(name)) return;
		this.busy.add(name);
		$card.find("button").prop("disabled", true);
		frappe
			.call({ method: "novapro_timeclock.approvals.decide", args: { name, status } })
			.then(() => {
				frappe.show_alert({
					message: status === "Approved" ? __("Approved") : __("Rejected"),
					indicator: status === "Approved" ? "green" : "red",
				});
			})
			.always(() => {
				this.busy.delete(name);
				this.load();
			});
	}
}

const STYLE = `
.time-approvals { max-width: 860px; margin: 0 auto; padding: var(--padding-md) 0 var(--padding-xl); }
.time-approvals .ta-section-title { font-size: var(--text-sm); font-weight: 600; color: var(--text-muted); text-transform: uppercase; letter-spacing: .04em; margin: 0 0 var(--margin-sm); }
.time-approvals .ta-decided-title { margin-top: var(--margin-xl); }
.time-approvals .ta-card { display: flex; gap: var(--margin-md); align-items: center; justify-content: space-between; padding: var(--padding-md) var(--padding-lg); margin-bottom: var(--margin-sm); background: var(--card-bg); border: 1px solid var(--border-color); border-radius: var(--border-radius-lg); }
.time-approvals .ta-main { min-width: 0; }
.time-approvals .ta-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--margin-sm); }
.time-approvals .ta-name { font-size: var(--text-lg); font-weight: 600; color: var(--text-color); }
.time-approvals .ta-kind { font-size: var(--text-xs); padding: 1px 6px; border-radius: var(--border-radius-sm); background: var(--bg-blue); color: var(--text-on-blue); }
.time-approvals .ta-kind.ta-ot { background: var(--bg-orange); color: var(--text-on-orange); }
.time-approvals .ta-day { color: var(--text-muted); font-size: var(--text-sm); }
.time-approvals .ta-what { margin-top: 4px; font-size: var(--text-md); color: var(--text-color); }
.time-approvals .ta-what s { color: var(--text-muted); }
.time-approvals .ta-extra { margin-left: 6px; font-weight: 600; color: var(--text-on-orange); }
.time-approvals .ta-reason { margin-top: 4px; color: var(--text-muted); font-size: var(--text-sm); white-space: pre-wrap; }
.time-approvals .ta-actions { display: flex; align-items: center; gap: var(--margin-sm); flex-shrink: 0; }
.time-approvals .ta-open { color: var(--text-muted); font-size: var(--text-sm); }
.time-approvals .ta-empty { padding: var(--padding-lg); color: var(--text-muted); background: var(--card-bg); border: 1px dashed var(--border-color); border-radius: var(--border-radius-lg); }
.time-approvals .ta-decided { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: var(--border-radius-lg); overflow: hidden; }
.time-approvals .ta-row { display: grid; grid-template-columns: 90px minmax(120px, 180px) 1fr auto; gap: var(--margin-sm); align-items: center; padding: 8px var(--padding-md); border-bottom: 1px solid var(--border-color); color: var(--text-color); text-decoration: none; }
.time-approvals .ta-row:last-child { border-bottom: 0; }
.time-approvals .ta-row:hover { background: var(--fg-hover-color); text-decoration: none; }
.time-approvals .ta-row-name { font-weight: 500; }
.time-approvals .ta-row-what, .time-approvals .ta-row-by { color: var(--text-muted); font-size: var(--text-sm); }
.time-approvals .ta-status { justify-self: start; }
@media (max-width: 640px) {
	.time-approvals { padding-left: 12px; padding-right: 12px; }
	.time-approvals .ta-card { flex-direction: column; align-items: stretch; }
	.time-approvals .ta-actions .btn { flex: 1; }
	.time-approvals .ta-row { grid-template-columns: 80px 1fr; }
	.time-approvals .ta-row-what, .time-approvals .ta-row-by { grid-column: 2; }
}
`;
