// SPDX-License-Identifier: Apache-2.0
/**
 * Builds the client into the `web` addon (`modora/addons/web/static/dist`), served at
 * `/web/static/web/dist/`. Besides the app, stable entry files expose the shared modules
 * that addon widgets import through the page's import map (ARCHITECTURE §10): `react.js`,
 * `react-jsx-runtime.js`, `react-dom.js` and `modora-web.js` (`@modora/web`). The app
 * itself imports the same chunks, so addons and the app share one React and one registry.
 */
import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { brotliCompressSync, constants, gzipSync } from "node:zlib";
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

/** Writes a Brotli (`.br`) and a gzip (`.gz`) copy next to each script, stylesheet, SVG and
 * JSON file of the bundle, which the `web` addon sends to browsers that accept them, so the
 * server never compresses per request. Copies that save less than 10% are not written. */
function precompress(): Plugin {
  return {
    name: "modora-precompress",
    apply: "build",
    writeBundle(options, bundle) {
      const dir = options.dir as string;
      for (const fileName of Object.keys(bundle)) {
        if (!/\.(js|mjs|css|svg|json)$/.test(fileName)) continue;
        const source = readFileSync(join(dir, fileName));
        if (source.length < 1024) continue;
        const copies: [string, Buffer][] = [
          [".br", brotliCompressSync(source, { params: { [constants.BROTLI_PARAM_QUALITY]: 11 } })],
          [".gz", gzipSync(source, { level: 9 })],
        ];
        for (const [suffix, data] of copies) {
          if (data.length < source.length * 0.9) writeFileSync(join(dir, fileName + suffix), data);
        }
      }
    },
  };
}

/** Writes the service worker (`src/sw.js`) with the files of this build and a version made of
 * them. The scripts and styles are all in it, so a page left open keeps working after another
 * release came; letters of other scripts than Latin are kept once a page used them. */
function serviceWorker(): Plugin {
  return {
    name: "modora-service-worker",
    apply: "build",
    enforce: "post",
    generateBundle(_options, bundle) {
      const files = Object.values(bundle)
        .filter(({ fileName }) => !/LICENSES|\.map$/.test(fileName) && (!fileName.endsWith(".woff2") || /inter-latin-opsz/.test(fileName)))
        .sort((a, b) => (a.fileName < b.fileName ? -1 : 1));
      const template = readFileSync(here("./src/sw.js"), "utf-8");
      const hash = createHash("sha256").update(template);
      for (const file of files) hash.update(file.fileName).update(file.type === "chunk" ? file.code : file.source);
      const paths = files.map(({ fileName }) => `/web/static/web/dist/${fileName}`);
      const source = template.replace("__VERSION__", hash.digest("hex").slice(0, 12)).replace("__FILES__", JSON.stringify(paths));
      this.emitFile({ type: "asset", fileName: "sw.js", source });
    },
  };
}

/** Lets the browser fetch the client together with the first script, which imports it only once
 * the language is known. */
function preloadStart(): Plugin {
  return {
    name: "modora-preload-start",
    apply: "build",
    transformIndexHtml: {
      order: "post",
      handler(_html, { bundle }) {
        const chunks = Object.values(bundle ?? {}).filter((file) => file.type === "chunk");
        const start = chunks.find((chunk) => chunk.name === "start");
        const wanted = new Set<string>();
        const follow = (fileName: string) => {
          if (wanted.has(fileName)) return;
          wanted.add(fileName);
          chunks.find((chunk) => chunk.fileName === fileName)?.imports.forEach(follow);
        };
        if (start) follow(start.fileName);
        return [...wanted].map((fileName) => ({ tag: "link", attrs: { rel: "modulepreload", crossorigin: true, href: `/web/static/web/dist/${fileName}` }, injectTo: "head" as const }));
      },
    },
  };
}

export default defineConfig({
  base: "/web/static/web/dist/",
  plugins: [react(), preloadStart(), thirdPartyLicenses(), serviceWorker(), precompress()],
  resolve: {
    alias: { "@modora/web": here("./src/sdk.ts") },
  },
  server: {
    proxy: {
      "^/(rpc|api|web/(translations|session|database|content|upload|health))": "http://localhost:8069",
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
