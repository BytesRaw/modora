# SPDX-License-Identifier: Apache-2.0
"""P3.1: addons from installed distributions (entry points) and from addons-path folders."""

import importlib

import pytest

import modora.addons
from modora.addons.base.models import MODELS as BASE_MODELS
from modora.modules import ModuleError, discover, model_definitions, resolve_order

MODEL_SOURCE = """
from modora import fields, models


class {cls}(models.Model):
    _name = "{model}"

    name = fields.Char()
"""


def install_fake_wheel(site, name, version="0.1.0"):
    """Lay out what installing a wheel of the addon produces: files + dist-info metadata."""
    package = site / "modora" / "addons" / name
    package.mkdir(parents=True)
    (package / "__manifest__.py").write_text(
        repr({"name": name.title(), "version": version}), encoding="utf-8"
    )
    (package / "__init__.py").write_text(
        MODEL_SOURCE.format(cls="Thing", model=f"{name}.thing"), encoding="utf-8"
    )
    info = site / f"modora_{name}-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: modora-{name}\nVersion: {version}\n", encoding="utf-8"
    )
    (info / "entry_points.txt").write_text(
        f"[modora.addons]\n{name} = modora.addons.{name}\n", encoding="utf-8"
    )


def test_addon_from_wheel_and_from_folder(tmp_path, write_addon, addons_dir, monkeypatch):
    site = tmp_path / "site"
    install_fake_wheel(site, "wheeled")
    monkeypatch.syspath_prepend(str(site))
    write_addon("folded", files={"__init__.py": MODEL_SOURCE.format(cls="Fold", model="folded.x")})

    addons = discover([addons_dir])
    assert addons["wheeled"].origin == "entry point"
    assert addons["folded"].origin == "addons path"
    assert addons["base"].origin == "entry point"  # declared by the modora distribution

    wheeled = importlib.import_module("modora.addons.wheeled")
    folded = importlib.import_module("modora.addons.folded")
    assert (wheeled.__file__ or "").startswith(str(site))
    assert (folded.__file__ or "").startswith(str(addons_dir))
    assert [d._name for d in model_definitions("wheeled")] == ["wheeled.thing"]
    assert [d._name for d in model_definitions("folded")] == ["folded.x"]


def test_addons_path_wins_over_installed_addon(tmp_path, write_addon, addons_dir, monkeypatch):
    site = tmp_path / "site"
    install_fake_wheel(site, "dup")
    monkeypatch.syspath_prepend(str(site))
    write_addon("dup", {"version": "9.0.0"})
    addons = discover([addons_dir])
    assert addons["dup"].origin == "addons path"
    assert addons["dup"].manifest.version == "9.0.0"
    assert (importlib.import_module("modora.addons.dup").__file__ or "").startswith(str(addons_dir))
    assert modora.addons.__path__[0] == str(addons_dir.resolve())


def test_missing_addons_path_folder(tmp_path):
    with pytest.raises(ModuleError, match="is not a folder"):
        discover([tmp_path / "nope"])


def test_resolve_order(write_addon, addons_dir):
    write_addon("a", {"depends": ["base"]})
    write_addon("b", {"depends": ["a"]})
    write_addon("c", {"depends": ["base"]})
    write_addon("d", {"depends": ["b", "c"]})
    addons = discover([addons_dir])
    assert resolve_order(addons, ["d"]) == ["base", "a", "c", "b", "d"]
    assert resolve_order(addons, ["c", "a"]) == ["base", "a", "c"]  # by depth, then name


def test_resolve_order_errors(write_addon, addons_dir):
    write_addon("x", {"depends": ["y"]})
    write_addon("y", {"depends": ["x"]})
    write_addon("z", {"depends": ["ghost"]})
    addons = discover([addons_dir])
    with pytest.raises(ModuleError, match=r"circular dependency: (x -> y -> x|y -> x -> y)"):
        resolve_order(addons, ["x"])
    with pytest.raises(ModuleError, match="'z' depends on 'ghost', which is not available"):
        resolve_order(addons, ["z"])
    with pytest.raises(ModuleError, match="'nothing' is not available"):
        resolve_order(addons, ["nothing"])


def test_model_definitions_keep_definition_order(write_addon, addons_dir):
    write_addon(
        "ordered",
        files={
            "__init__.py": "from . import models",
            "models/__init__.py": "from . import second, first",
            "models/first.py": MODEL_SOURCE.format(cls="First", model="ordered.first"),
            "models/second.py": MODEL_SOURCE.format(cls="Second", model="ordered.second")
            + "\n\nclass SecondMore(models.Model):\n    _inherit = 'ordered.second'\n",
        },
    )
    discover([addons_dir])
    names = [(d.__name__) for d in model_definitions("ordered")]
    assert names == ["Second", "SecondMore", "First"]  # import order, then source order


def test_base_models_list_matches_the_collected_definitions():
    from modora.addons.base import views

    view_classes = [
        v for v in vars(views).values() if isinstance(v, type) and v.__module__ == views.__name__
    ]
    assert model_definitions("base") == [*BASE_MODELS, *view_classes]
