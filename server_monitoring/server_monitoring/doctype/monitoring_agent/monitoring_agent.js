frappe.ui.form.on("Monitoring Agent", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Generate Secret"), () => {
			frappe.confirm(
				__("This replaces the current secret. The running agent stops authenticating until its config file is updated. Continue?"),
				() =>
					frm.call("generate_secret").then((r) => {
						const d = new frappe.ui.Dialog({
							title: __("New agent secret"),
							fields: [
								{
									fieldtype: "HTML",
									options: `<p>${__("Copy this into the agent config file now. It will not be shown again.")}</p>
										<pre style="white-space:pre-wrap;word-break:break-all;user-select:all">${frappe.utils.escape_html(r.message)}</pre>
										<p class="text-muted">${__("Agent ID")}: <code>${frappe.utils.escape_html(frm.doc.name)}</code></p>`,
								},
							],
						});
						d.show();
						frm.reload_doc();
					})
			);
		});
	},
});
