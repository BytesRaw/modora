# SPDX-License-Identifier: Apache-2.0
"""P4.5: `modora module install|upgrade|uninstall|list`."""


def _states(cli, url, *extra):
    output = cli("module", "list", "-d", url, *extra).output
    rows = [line.split() for line in output.splitlines()[1:]]
    return {row[0]: row[1] for row in rows}


def test_module_commands(cli, db_urls, addons_dir):
    url = db_urls("mods")
    addons = ("--addons-path", str(addons_dir))
    missing = cli("module", "list", "-d", url, ok=False)
    assert missing.exit_code == 1
    assert "modora db init" in missing.output
    cli("db", "init", "-d", url)
    states = _states(cli, url, *addons)
    assert states["base"] == "installed"
    assert states["shop"] == "uninstalled"
    assert states["locale"] == "uninstalled"
    assert "installed: shop" in cli("module", "install", "shop", "-d", url, *addons).output
    assert "nothing to install" in cli("module", "install", "shop", "-d", url, *addons).output
    assert _states(cli, url, *addons, "--installed") == {
        "base": "installed",
        "shop": "installed",
        "web": "installed",
    }
    preview = cli("module", "upgrade", "--dry-run", "-d", url, *addons).output
    assert "drops: nothing" in preview
    assert "dry run: nothing was changed" in preview
    assert "upgraded: shop" in cli("module", "upgrade", "shop", "-d", url, *addons).output
    assert "all modules" in cli("module", "upgrade", "-d", url, *addons).output
    unknown = cli("module", "install", "nope", "-d", url, *addons, ok=False)
    assert "not available" in unknown.output
    refused = cli("module", "uninstall", "shop", "-d", url, *addons, input="n\n", ok=False)
    assert refused.exit_code == 1
    result = cli("module", "uninstall", "shop", "-d", url, *addons, "--yes")
    assert "uninstalled: shop" in result.output
    assert _states(cli, url, *addons)["shop"] == "uninstalled"
    base = cli("module", "uninstall", "base", "-d", url, "--yes", ok=False)
    assert "cannot be uninstalled" in base.output
