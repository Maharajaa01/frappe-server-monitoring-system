app_name = "server_monitoring"
app_title = "Server Monitoring"
app_publisher = "Maharaja"
app_description = "This App Is used To Monitor the Frappe Sites Server Usage Data base Usage and Performance Traffic"
app_email = "vijaymaharajan38@gmail.com"
app_license = "mit"

add_to_apps_screen = [
	{
		"name": "server_monitoring",
		"logo": "/assets/server_monitoring/images/logo.svg",
		"title": "Server Monitor",
		"route": "/monitor",
		"has_permission": "server_monitoring.permissions.has_app_permission",
	}
]

scheduler_events = {
	"cron": {
		# Liveness bookkeeping; the dashboard also derives it live from the heartbeat age.
		"*/2 * * * *": ["server_monitoring.tasks.mark_stale_agents", "server_monitoring.alerts.evaluate"],
	},
	"daily": ["server_monitoring.tasks.purge_old_metrics"],
}

# The Vue app handles its own client-side routes under /monitor.
website_route_rules = [{"from_route": "/monitor/<path:app_path>", "to_route": "monitor"}]
