// The monitoring interface is the Vue app at /monitor. This desk page only forwards
// old bookmarks and the desk's own links to it.
frappe.pages["server-monitor"].on_page_load = function () {
	window.location.replace("/monitor");
};
