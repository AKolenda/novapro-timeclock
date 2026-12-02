frappe.ui.form.on("Time Change Request", {
	refresh(frm) {
		const canDecide = frappe.user.has_role("Time Approver") || frappe.user.has_role("System Manager");
		if (frm.is_new() || frm.doc.status !== "Pending" || !canDecide) return;
		frm.add_custom_button(__("Approve"), () => {
			frm.set_value("status", "Approved");
			frm.save();
		}).addClass("btn-primary");
		frm.add_custom_button(__("Reject"), () => {
			frm.set_value("status", "Rejected");
			frm.save();
		});
	},
});
