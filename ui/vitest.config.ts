import { defineConfig } from "vitest/config";

// One run for the whole workspace: each package is a project (its tests pick jsdom with a file comment), and the coverage floor
// is measured over the cubes' source. The floors sit just under what the suite reaches, so a cube that loses its tests fails the run.
export default defineConfig({
  test: {
    projects: ["src/packages/*"],
    coverage: {
      provider: "v8",
      include: ["src/packages/*/src/**/*.ts"],
      exclude: ["**/*.test.ts", "**/fixture.ts"],
      thresholds: { lines: 90, branches: 70 },
    },
  },
});
