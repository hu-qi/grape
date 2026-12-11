"""依赖声明检查：能抓到「模块级 import 但清单里没有」，且不误报惰性依赖。"""
from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "check-undeclared-deps.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("check_undeclared_deps", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fixture(root: pathlib.Path, requirements: str, files: dict[str, str]):
    (root / "src").mkdir(parents=True)
    (root / "requirements-local.txt").write_text(requirements, encoding="utf-8")
    for rel, body in files.items():
        path = root / "src" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")


def test_repository_declares_every_module_level_import():
    tool = load_tool()
    report = tool.audit(ROOT)
    assert report["passed"], report["undeclared"]


def test_missing_module_level_dependency_fails(tmp_path):
    """4cc5abbab 的实际形态：pymysql 在模块级 import，但清单里只在注释里提过。"""
    _fixture(tmp_path,
             "# requirements-local.txt\nfastapi>=0.100\n# pymysql 可选（注释里写了，但实际用）\n",
             {"db.py": "import pymysql\nimport fastapi\n"})
    result = subprocess.run([sys.executable, str(TOOL), "--root", str(tmp_path)],
                            capture_output=True, text=True)
    assert result.returncode == 1, result.stdout
    assert "pymysql" in result.stderr


def test_lazy_function_level_import_is_allowed(tmp_path):
    """PIL / rapidocr 这类可选项在函数内 import，不该要求出现在清单里。"""
    _fixture(tmp_path, "fastapi>=0.100\n",
             {"img.py": "def f():\n    from PIL import Image\n    return Image\n"})
    result = subprocess.run([sys.executable, str(TOOL), "--root", str(tmp_path)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_stdlib_and_transitive_are_skipped(tmp_path):
    _fixture(tmp_path, "fastapi>=0.100\n",
             {"api.py": "import json, os\nfrom typing import Any\nimport pydantic\nimport starlette\n"})
    result = subprocess.run([sys.executable, str(TOOL), "--root", str(tmp_path)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_import_inside_try_is_still_module_level(tmp_path):
    """try/except 包住的模块级 import 仍然会在启动时执行，必须算依赖。"""
    _fixture(tmp_path, "fastapi>=0.100\n",
             {"opt.py": "try:\n    import lark_oapi\nexcept ImportError:\n    lark_oapi = None\n"})
    result = subprocess.run([sys.executable, str(TOOL), "--root", str(tmp_path)],
                            capture_output=True, text=True)
    assert result.returncode == 1, result.stdout
    assert "lark_oapi" in result.stderr
