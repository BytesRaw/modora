# SPDX-License-Identifier: Apache-2.0
"""The Python examples of the README run as written."""

import re
from pathlib import Path

import pytest

README = Path(__file__).resolve().parents[3] / "README.md"


def test_readme_examples_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocks = re.findall(r"```python\n(.*?)```", README.read_text(encoding="utf-8"), re.DOTALL)
    assert len(blocks) >= 3
    monkeypatch.chdir(tmp_path)  # the example creates ./shop.db
    namespace: dict = {"__name__": "readme_example"}
    for block in blocks:
        exec(compile(block, str(README), "exec"), namespace)
    assert (tmp_path / "shop.db").exists()
    namespace["registry"].database.dispose()


def test_package_readme_example_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The example of the package README (the PyPI page) runs as written."""
    readme = Path(__file__).resolve().parents[1] / "README.md"
    blocks = re.findall(r"```python\n(.*?)```", readme.read_text(encoding="utf-8"), re.DOTALL)
    assert len(blocks) == 1
    monkeypatch.chdir(tmp_path)  # the example creates ./shop.db
    namespace: dict = {"__name__": "package_readme_example"}
    exec(compile(blocks[0], str(readme), "exec"), namespace)
    assert (tmp_path / "shop.db").exists()
    namespace["registry"].database.dispose()
