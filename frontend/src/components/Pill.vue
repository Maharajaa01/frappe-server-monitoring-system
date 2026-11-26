<script setup>
// kind: ok | warn | bad | unknown. The marker's shape changes with the state, not only its colour.
defineProps({ kind: { type: String, default: "unknown" } });
</script>

<template>
	<span class="pill" :class="kind"><i></i><slot /></span>
</template>
