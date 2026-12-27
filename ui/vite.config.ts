import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { viteSingleFile } from "vite-plugin-singlefile";

// The shell app is built into one self-contained file, committed in ui/built and served by `python -m yosefactory.serve`:
// running the factory needs no node. The Vite root is the app; the output folder is relative to it.
export default defineConfig({
  root: "src/apps/shell",
  base: "./",
  plugins: [react(), viteSingleFile()],
  build: { outDir: "../../../built", emptyOutDir: true },
});
