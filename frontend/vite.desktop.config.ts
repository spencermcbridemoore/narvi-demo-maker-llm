// The desktop grader's UI (DESKTOP_PLAN.md): only the grader (src/desktop/main.tsx), built
// into dist-desktop for the local server in backend/app/desktop to serve. API calls are
// relative (.env.desktop), so the page talks to the server that served it.
//   npm run build:desktop
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist-desktop",
    emptyOutDir: true,
    rolldownOptions: { input: "desktop.html" },
  },
});
