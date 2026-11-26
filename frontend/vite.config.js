import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// Built into the app's public folder, so nginx serves it at /assets/server_monitoring/frontend/.
export default defineConfig({
	plugins: [vue()],
	build: { outDir: "../server_monitoring/public/frontend", emptyOutDir: true, target: "es2019", sourcemap: false },
});
