frappe.listview_settings["Time Change Request"] = {
	get_indicator(doc) {
		const colors = { Pending: "orange", Approved: "green", Rejected: "red" };
		return [__(doc.status), colors[doc.status], "status,=," + doc.status];
	},
};
