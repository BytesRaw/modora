# Addons

Separately packaged addons, one Python distribution per folder: the reference apps (`shop`,
`shop_discount`, PLAN P8) and examples of how third-party addons are packaged:

- `widget_example`: a field widget shipped as a prebuilt ES module, loaded by the web client
  through its import map without rebuilding it.

First-party addons (`base`, `web`, `locale`, `contact`, `mail`, …) are built into the `modora`
package instead: `packages/modora/src/modora/addons/<name>/`, tests in
`packages/modora/tests/addons/<name>/` (see ARCHITECTURE.md §5.1).
