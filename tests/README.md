# Tests of the whole workspace

- `addons/`: small addons that exist for the tests, one Python distribution per folder. They are
  not published, and nothing outside the tests, the benchmarks and the upgrade check uses them:
  - `shop`: orders and order lines with a confirmation workflow, numbering, a printed order and a
    confirmation email sent by a job;
  - `shop_discount`: extends `shop.order` from a second module: fields, compute, confirmation,
    printed totals and views;
  - `crm_shop`: orders of the shop made from deals of the CRM;
  - `widget_example`: a field widget shipped as a prebuilt ES module, loaded by the web client
    through its import map without rebuilding it.
- `test_*.py`: tests that use several addons together.

Each addon is laid out and packaged like one of a third party: `__manifest__.py`, `models/`,
`tests/`, … with its `pyproject.toml` and `README.md` next to the manifest. The wheel maps the
folder to `modora/addons/<name>/`; `uv sync` installs it in editable mode and Modora finds it
through the install's `direct_url.json` (ARCHITECTURE.md §5.1).

The tests of the framework and of the built-in addons are in `packages/modora/tests/`.
