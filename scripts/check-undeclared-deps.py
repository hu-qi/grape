#!/usr/bin/env python3
"""模块级 import 必须能在依赖清单里找到（Issue #452 后续）。

背景：4cc5abbab 之前 `requirements-local.txt` 把 pymysql/DBUtils/lark-oapi 当成「可选」写在注释里，
而它们在启动路径上被**模块级** import —— 于是 `pip install -r requirements-local.txt` 装出来的环境
一启动就 ImportError。问题不在代码，在于「声明」与「实际依赖」之间没有任何检查。

本脚本只检查**模块级**（顶层或类体）import：
- 函数内 import 视为**惰性/可选**依赖（如 PIL / rapidocr_onnxruntime），不要求出现在清单里；
- 标准库、本仓自身模块、`src.*` 一律跳过；
- `TRANSITIVE` 列出由其它依赖必然带入的包（fastapi→starlette/pydantic 等），显式声明比隐式吞掉好。

用法：
    python3 scripts/check-undeclared-deps.py            # 检查并打印
    python3 scripts/check-undeclared-deps.py --json out.json
退出码：0 = 全部已声明；1 = 存在未声明依赖。
"""
from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sys

# import 名 → PyPI 分发名（大小写/连字符不同，必须显式映射）
DISTRIBUTION = {
    "yaml": "pyyaml",
    "PIL": "pillow",
    "jose": "python-jose",
    "dotenv": "python-dotenv",
    "DBUtils": "dbutils",
    "lark_oapi": "lark-oapi",
    "esdk_obs_python": "esdk-obs-python",
    "requests_toolbelt": "requests-toolbelt",
    "multipart": "python-multipart",
    "prometheus_client": "prometheus-client",
    "opentelemetry": "opentelemetry-api",
    "grpc": "grpcio",
    "dateutil": "python-dateutil",
    "pkg_resources": "setuptools",
    "OpenSSL": "pyopenssl",
    "nacl": "pynacl",
}

# 由其它依赖必然带入的包：不要求在本仓清单里重复声明，但列出来便于审计
TRANSITIVE = {"pydantic", "starlette", "urllib3", "anyio", "sniffio", "idna", "certifi", "charset_normalizer"}

REQUIREMENT_FILES = ("requirements.txt", "requirements-local.txt", "requirements-worker.txt",
                     "requirements-dev.txt")


def _strip_comments(text: str) -> str:
    """必须剔除注释：4cc5abbab 之前 pymysql/DBUtils/lark-oapi 正是**写在注释里当「可选」**，
    若把注释也算作「已声明」，这个检查就会对当年的 bug 视而不见（自测已覆盖此场景）。"""
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def declared_text(root: pathlib.Path) -> str:
    text = ""
    for name in REQUIREMENT_FILES:
        path = root / name
        if path.exists():
            text += _strip_comments(path.read_text(encoding="utf-8", errors="replace")) + "\n"
    pyproject = root / "pyproject.toml"
    if pyproject.exists():
        text += _strip_comments(pyproject.read_text(encoding="utf-8", errors="replace"))
    return text.lower()


def module_level_imports(root: pathlib.Path) -> dict[str, set[str]]:
    """收集**模块级** import 的顶层包名 → 出现位置。"""
    found: dict[str, set[str]] = {}

    def visit_statements(statements, file_path: str):
        for node in statements:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found.setdefault(alias.name.split(".")[0], set()).add(file_path)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    found.setdefault(node.module.split(".")[0], set()).add(file_path)
            elif isinstance(node, ast.If):
                # `if TYPE_CHECKING:` / try/except 里的导入仍属于模块级
                visit_statements(node.body, file_path)
                visit_statements(node.orelse, file_path)
            elif isinstance(node, ast.Try):
                visit_statements(node.body, file_path)
                for handler in node.handlers:
                    visit_statements(handler.body, file_path)
                visit_statements(node.orelse, file_path)
                visit_statements(node.finalbody, file_path)

    for path in sorted((root / "src").rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        visit_statements(tree.body, str(path))
    return found


def audit(root: pathlib.Path) -> dict:
    declared = declared_text(root)
    # `src` 自身也是包名（`from src.config import log`），与 src/ 下的子包一起跳过
    local_packages = {p.name for p in (root / "src").iterdir() if p.is_dir()} | {(root / "src").name}
    stdlib = set(sys.stdlib_module_names)
    undeclared = []
    for module, files in sorted(module_level_imports(root).items()):
        if module in stdlib or module in local_packages or module in TRANSITIVE:
            continue
        distribution = DISTRIBUTION.get(module, module)
        if distribution.lower() in declared or module.lower() in declared:
            continue
        undeclared.append({"module": module, "distribution": distribution,
                           "files": sorted(files)[:3]})
    return {"undeclared": undeclared, "passed": not undeclared}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path("."))
    parser.add_argument("--json", dest="json_out", type=pathlib.Path, default=None)
    args = parser.parse_args(argv)

    report = audit(args.root)
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if report["undeclared"]:
        for item in report["undeclared"]:
            print(f"未声明依赖：{item['module']}（分发名 {item['distribution']}）{item['files']}",
                  file=sys.stderr)
        return 1
    print("ok: 模块级 import 均已在依赖清单中声明")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
