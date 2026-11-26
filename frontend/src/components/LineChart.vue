<script setup>
// Time-series line chart. One y-axis: every series in a chart shares a unit.
// The x-axis always spans the whole requested window, so an outage shows as a gap.
import { computed, ref, onMounted, onBeforeUnmount } from "vue";
import { clock } from "../format";

const props = defineProps({
	points: { type: Array, required: true }, // [{ t: epoch, [key]: number|null }]
	series: { type: Array, required: true }, // [{ key, name, color }]
	fmt: { type: Function, required: true },
	now: Number,
	window: Number, // seconds
	bucket: { type: Number, default: 60 },
	offset: { type: Number, default: 0 },
	max: Number, // fixed top of the axis (e.g. 100 for percentages)
	binary: Boolean, // round the axis in powers of two (bytes)
	label: String,
});
const el = ref(null);
const W = ref(0), H = ref(0);
const hover = ref(null);
let observer;
onMounted(() => {
	observer = new ResizeObserver(() => {
		W.value = el.value.clientWidth;
		H.value = el.value.clientHeight;
	});
	observer.observe(el.value);
});
onBeforeUnmount(() => observer?.disconnect());

const M = { l: 48, r: 10, t: 8, b: 22 };
const t0 = computed(() => props.now - props.window);
const visible = computed(() => props.points.filter((p) => p.t >= t0.value));
const hasData = computed(() => visible.value.some((p) => props.series.some((s) => p[s.key] != null)));
const top = computed(() => {
	if (props.max) return props.max;
	const peak = Math.max(0, ...visible.value.flatMap((p) => props.series.map((s) => p[s.key] || 0)));
	const base = props.binary ? 2 : 10;
	const step = Math.pow(base, Math.floor(Math.log(peak || 1) / Math.log(base)));
	return Math.max(step, Math.ceil((peak * 1.1) / step) * step) || 1;
});
const x = (t) => M.l + ((t - t0.value) / props.window) * (W.value - M.l - M.r);
const y = (v) => M.t + (H.value - M.t - M.b) * (1 - Math.min(v, top.value) / top.value);
const dateMode = computed(() => (props.window > 3 * 86400 ? "date" : props.window > 86400 ? "both" : "time"));
const xTicks = computed(() => {
	const n = W.value < 420 || dateMode.value === "both" ? 3 : 5;
	return Array.from({ length: n }, (_, i) => {
		const t = t0.value + (props.window * i) / (n - 1);
		return { x: x(t), text: clock(t, props.offset, dateMode.value), anchor: i === 0 ? "start" : i === n - 1 ? "end" : "middle" };
	});
});
const yTicks = computed(() => [0, 0.5, 1].map((f) => ({ y: y(top.value * f), text: props.fmt(top.value * f) })));
const drawn = computed(() =>
	props.series.map((s) => {
		let d = "", previous = null, run = 0;
		const dots = [];
		const close = () => run === 1 && previous && dots.push({ x: x(previous.t), y: y(previous[s.key]) });
		for (const p of visible.value) {
			if (p[s.key] == null) continue;
			// A missing bucket breaks the line; it is not bridged.
			if (!previous || p.t - previous.t > props.bucket * 2.5) {
				close();
				run = 0;
			}
			d += `${run ? "L" : "M"}${x(p.t).toFixed(1)},${y(p[s.key]).toFixed(1)}`;
			run++;
			previous = p;
		}
		close();
		return { ...s, d, dots };
	})
);
function move(event) {
	const cx = (event.touches ? event.touches[0] : event).clientX - el.value.getBoundingClientRect().left;
	let best = null;
	for (const p of visible.value) if (!best || Math.abs(x(p.t) - cx) < Math.abs(x(best.t) - cx)) best = p;
	hover.value = best;
}
const tipStyle = computed(() => {
	if (!hover.value) return {};
	const px = x(hover.value.t);
	return px > W.value * 0.6 ? { right: `${W.value - px + 12}px` } : { left: `${px + 12}px` };
});
</script>

<template>
	<div ref="el" class="chart">
		<div v-if="W && !hasData" class="state">No samples in this period yet.</div>
		<template v-else-if="W">
			<svg role="img" :aria-label="label" @mousemove="move" @mouseleave="hover = null" @touchstart.passive="move" @touchmove.passive="move" @touchend="hover = null">
				<g v-for="tick in yTicks" :key="tick.text + tick.y">
					<line class="gridline" :x1="M.l" :x2="W - M.r" :y1="tick.y" :y2="tick.y" />
					<text :x="M.l - 6" :y="tick.y + 4" text-anchor="end">{{ tick.text }}</text>
				</g>
				<text v-for="tick in xTicks" :key="tick.x" :x="tick.x" :y="H - 5" :text-anchor="tick.anchor">{{ tick.text }}</text>
				<g v-for="s in drawn" :key="s.key">
					<path class="series" :d="s.d" :style="{ stroke: s.color }" />
					<circle v-for="dot in s.dots" :key="dot.x" :cx="dot.x" :cy="dot.y" r="2.5" :style="{ fill: s.color }" />
				</g>
				<g v-if="hover">
					<line class="cross" :x1="x(hover.t)" :x2="x(hover.t)" :y1="M.t" :y2="H - M.b" />
					<template v-for="s in series" :key="s.key">
						<circle v-if="hover[s.key] != null" :cx="x(hover.t)" :cy="y(hover[s.key])" r="4" :style="{ fill: s.color, stroke: 'var(--surface)', strokeWidth: 2 }" />
					</template>
				</g>
				<rect :x="M.l" :y="M.t" :width="Math.max(0, W - M.l - M.r)" :height="Math.max(0, H - M.t - M.b)" fill="transparent" />
			</svg>
			<div v-if="hover" class="tip" :style="tipStyle">
				<div class="when">{{ clock(hover.t, offset, "both") }}</div>
				<div v-for="s in series" :key="s.key"><i class="key" :style="{ background: s.color }"></i>{{ s.name }} <strong>{{ hover[s.key] == null ? "–" : fmt(hover[s.key]) }}</strong></div>
			</div>
		</template>
	</div>
</template>
