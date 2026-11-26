<script setup>
// Loading, failure and offline states shared by every view.
defineProps({ loading: Boolean, error: Object, hasData: Boolean });
defineEmits(["retry"]);
</script>

<template>
	<template v-if="loading && !hasData">
		<div class="skeleton"></div>
		<div class="cols"><div class="skeleton tall"></div><div class="skeleton tall"></div></div>
	</template>
	<div v-else-if="error && !hasData" class="panel">
		<div class="state">
			<strong>{{ error.offline ? "You are offline" : "This page could not be loaded" }}</strong>
			{{ error.offline ? "Monitoring data is live, so nothing is shown here without a connection." : error.message }}
			<p style="margin-top: 14px"><button class="btn" @click="$emit('retry')">Try again</button></p>
		</div>
	</div>
	<div v-else-if="error" class="notice">
		<strong>{{ error.offline ? "Connection lost." : "The last refresh failed." }}</strong>
		What you see below is from the last successful load and is not being updated.
		<button class="btn" style="margin-left: 8px" @click="$emit('retry')">Try again</button>
	</div>
</template>
