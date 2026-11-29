# Widget example

An example of a separately packaged addon that adds a **field widget** to the web client
without rebuilding it (ARCHITECTURE §10). It depends on `contact` and shows the colour of
contact tags as swatches.

- `static/dist/widget_example.js` is an ES module. The server lists every installed addon's
  `static/dist/*.js` in the session info, and the client imports them at start.
- The module imports `react/jsx-runtime` and `@modora/web`. The page's import map resolves
  them to the client's own React and SDK, so the module ships no copy of either.
- `views.py` makes the tag views use the widget, through view inheritance.

The module is written by hand here, so the example needs no build step. A real addon would
build it from TSX with Vite in library mode, marking `react`, `react/jsx-runtime` and
`@modora/web` as external:

```ts
// vite.config.ts of an addon
export default defineConfig({
  build: {
    lib: { entry: "src/index.tsx", formats: ["es"], fileName: () => "widget_example.js" },
    outDir: "modora/addons/widget_example/static/dist",
    rollupOptions: { external: ["react", "react/jsx-runtime", "@modora/web"] },
  },
});
```
