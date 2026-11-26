<script setup>
import { store } from "../store";
</script>

<template>
	<div class="panel">
		<div class="state">
			<strong>No server is registered yet</strong>
			On the server, register it and write the agent's config with:
			<p style="margin-top: 10px"><code>bench --site {{ store.boot?.site }} execute server_monitoring.setup.provision.provision_local_agent</code></p>
		</div>
	</div>
</template>
