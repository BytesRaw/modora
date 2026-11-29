// SPDX-License-Identifier: Apache-2.0
/**
 * Builds the client into the `web` addon (`modora/addons/web/static/dist`), served at
 * `/web/static/web/dist/`. Besides the app, stable entry files expose the shared modules
 * that addon widgets import through the page's import map (ARCHITECTURE §10): `react.js`,
 * `react-jsx-runtime.js`, `react-dom.js` and `modora-web.js` (`@modora/web`). The app
 * itself imports the same chunks, so addons and the app share one React and one registry.
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));
const SHARED = new Set(["react", "react-jsx-runtime", "react-dom", "modora-web"]);

/** Writes `THIRD-PARTY-LICENSES.txt` next to the bundle: the name, version, license and
 * license text of every npm package bundled into it (shipped in the `modora` wheel). */
function thirdPartyLicenses(): Plugin {
  return {
    name: "modora-third-party-licenses",
    apply: "build",
    generateBundle() {
      const found = new Map<string, string>();
      for (const id of this.getModuleIds()) {
        const path = id.replace(/^\0/, "").split("?")[0];
        if (!path.includes("node_modules")) continue;
        for (let dir = dirname(path); dir !== dirname(dir); dir = dirname(dir)) {
          const manifest = join(dir, "package.json");
          if (!existsSync(manifest)) continue;
          const data = JSON.parse(readFileSync(manifest, "utf-8"));
          if (!data.name) continue;
          const key = `${data.name}@${data.version}`;
          if (!found.has(key)) {
            const file = readdirSync(dir).find((name) => /^(licen[cs]e|copying)(\.|$)/i.test(name));
            const text = file ? readFileSync(join(dir, file), "utf-8").trim() : "(no license file)";
            found.set(key, `${key} (${data.license ?? "unknown"})\n\n${text}`);
          }
          break;
        }
      }
      const entries = [...found.keys()].sort().map((key) => found.get(key));
      const header = "Third-party components bundled into the Modora web client\n";
      this.emitFile({
        type: "asset",
        fileName: "THIRD-PARTY-LICENSES.txt",
        source: `${header}\n${entries.join(`\n\n${"=".repeat(78)}\n\n`)}\n`,
      });
    },
  };
}

export default defineConfig({
  base: "/web/static/web/dist/",
  plugins: [react(), thirdPartyLicenses()],
  resolve: {
    alias: { "@modora/web": here("./src/sdk.ts") },
  },
  server: {
    proxy: {
      "^/(rpc|api|web/(session|database|content|upload|health))": "http://localhost:8069",
    },
  },
  build: {
    outDir: here("../../../packages/modora/src/modora/addons/web/static/dist"),
    emptyOutDir: true,
    target: "es2022",
    sourcemap: false,
    rollupOptions: {
      input: {
        index: here("./index.html"),
        react: here("./src/shims/react.ts"),
        "react-jsx-runtime": here("./src/shims/jsx-runtime.ts"),
        "react-dom": here("./src/shims/react-dom.ts"),
        "modora-web": here("./src/sdk.ts"),
      },
      preserveEntrySignatures: "strict",
      output: {
        entryFileNames: (chunk) => (SHARED.has(chunk.name) ? "[name].js" : "assets/[name]-[hash].js"),
        chunkFileNames: "assets/[name]-[hash].js",
        assetFileNames: "assets/[name]-[hash][extname]",
      },
    },
  },
});
