# Addons

Separately packaged addons, one Python distribution per folder: the reference apps (`shop`,
`shop_discount`, PLAN P8) and examples of how third-party addons are packaged:

- `shop`: orders and order lines with a confirmation workflow, numbering, a printed order and a
  confirmation email sent by a job (the reference app of PLAN P8.1);
- `shop_discount`: extends `shop.order` from a second module, its fields, compute, confirmation,
  printed totals and views (the modularity showcase of PLAN P8.2);
- `widget_example`: a field widget shipped as a prebuilt ES module, loaded by the web client
  through its import map without rebuilding it.

Each folder is the addon itself, laid out like a built-in addon (`__manifest__.py`, `models/`,
`tests/`, …), with its `pyproject.toml` and `README.md` next to the manifest. The wheel maps the
folder to `modora/addons/<name>/`; `uv sync` installs it in editable mode and Modora finds it
through the install's `direct_url.json` (ARCHITECTURE.md §5.1). `tests/` holds the tests that use
several of these addons together; it is not an addon.

First-party addons (`base`, `web`, `locale`, `contact`, `mail`, …) are built into the `modora`
package instead: `packages/modora/src/modora/addons/<name>/`, tests in
`packages/modora/tests/addons/<name>/` (see ARCHITECTURE.md §5.1).
