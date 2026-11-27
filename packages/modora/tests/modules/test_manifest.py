# SPDX-License-Identifier: Apache-2.0
"""P3.2: manifests are parsed without executing them and validated with clear errors."""

import pytest

from modora.modules import ManifestError, load_manifest
from modora.modules.manifest import parse_version


def test_valid_manifest(write_addon):
    path = write_addon(
        "shop",
        {
            "name": "Shop",
            "version": "1.2.0",
            "summary": "Orders",
            "depends": ["contact"],
            "data": ["security/groups.py", "security/sys.access.csv"],
            "demo": ["demo/orders.py"],
            "application": True,
            "auto_install": ["contact"],
            "post_init": "setup",
        },
        {
            "security/groups.py": "RECORDS = []",
            "security/sys.access.csv": "id,name\n",
            "demo/orders.py": "RECORDS = []",
        },
    )
    manifest = load_manifest(path)
    assert manifest.name == "shop"
    assert manifest.title == "Shop"
    assert manifest.version_info == (1, 2, 0)
    assert manifest.depends == ("contact",)
    assert manifest.auto_install == ("contact",)
    assert manifest.application is True
    assert manifest.post_init == "setup"
    assert manifest.files("data") == [path / "security/groups.py", path / "security/sys.access.csv"]
    assert manifest.license == "Apache-2.0"  # default


def test_manifest_is_not_executed(addons_dir):
    folder = addons_dir / "evil"
    folder.mkdir()
    (folder / "__manifest__.py").write_text("{'name': __import__('os').getcwd()}", encoding="utf-8")
    with pytest.raises(ManifestError, match="not a dict literal"):
        load_manifest(folder)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("[1, 2]", "must be a dict literal"),
        ("{'name': 'X',", "not a dict literal"),
        ("{'version': '0.1.0'}", "missing required key 'name'"),
        ("{'name': 'X', 'colour': 'red'}", "unknown key(s) 'colour'"),
        ("{'name': 'X', 'depends': 'base'}", "'depends' must be a list of module names"),
        ("{'name': 'X', 'depends': ['Base']}", "invalid module name 'Base'"),
        ("{'name': 'X', 'depends': ['a', 'a']}", "lists a module twice"),
        ("{'name': 'X', 'depends': ['mod']}", "cannot depend on itself"),
        ("{'name': 'X', 'version': '1.x'}", "invalid version '1.x'"),
        ("{'name': 'X', 'application': 'yes'}", "'application' must be True or False"),
        ("{'name': 'X', 'data': ['missing.py']}", "file 'missing.py' not found"),
        ("{'name': 'X', 'data': ['../outside.py']}", "must be a path inside the addon"),
        ("{'name': 'X', 'data': ['notes.txt']}", "must be a .py or .csv file"),
        ("{'name': 'X', 'post_init': 'not a name'}", "must name a function"),
    ],
)
def test_invalid_manifests(addons_dir, content, message):
    folder = addons_dir / "mod"
    folder.mkdir()
    (folder / "__manifest__.py").write_text(content, encoding="utf-8")
    (folder / "notes.txt").write_text("", encoding="utf-8")
    with pytest.raises(ManifestError) as info:
        load_manifest(folder)
    assert message in str(info.value)
    assert str(folder / "__manifest__.py") in str(info.value)  # errors name the file


def test_invalid_folder_name(addons_dir):
    folder = addons_dir / "My-Addon"
    folder.mkdir()
    (folder / "__manifest__.py").write_text("{'name': 'X'}", encoding="utf-8")
    with pytest.raises(ManifestError, match="invalid module name 'My-Addon'"):
        load_manifest(folder)


def test_missing_manifest(addons_dir):
    with pytest.raises(ManifestError, match="cannot read the manifest"):
        load_manifest(addons_dir / "nothing")


def test_versions_compare_numerically():
    assert parse_version("0.10.0") > parse_version("0.9.1")
    with pytest.raises(ValueError, match="invalid version"):
        parse_version("1")
