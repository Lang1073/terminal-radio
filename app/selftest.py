# -*- coding: utf-8 -*-
"""启动自检：找出「用了但没定义/没导入」的名字

这类错误 Python 语法检查过得去，只有真正执行到那一行才炸。
用 AST 做一次近似检查，启动时跑一遍，把问题提前暴露。
"""
import ast
import builtins
import os
import traceback

from .paths import ROOT, FROZEN

BUILTINS = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__package__", "__spec__", "__loader__",
    "self", "cls",
}


def _bound_names(tree):
    """模块里所有被绑定过的名字（近似：不区分作用域）"""
    bound = set(BUILTINS)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for al in node.names:
                if al.name == "*":
                    continue
                bound.add((al.asname or al.name).split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
    return bound


def check_file(path):
    """返回 [(名字, 行号), ...]"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            src = fh.read()
        tree = ast.parse(src, filename=path)
    except Exception:
        return [("<语法错误>", 0)]

    bound = _bound_names(tree)
    missing = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in bound and node.id not in missing:
                missing[node.id] = node.lineno
    return sorted(missing.items(), key=lambda kv: kv[1])


def iter_sources():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs
                   if d not in (".venv", "node_modules", "tools", "out",
                                "__pycache__", "_internal", "build")]
        for name in files:
            if name.endswith(".py"):
                yield os.path.join(base, name)


def run(verbose=False, with_imports=False):
    """返回问题列表；空列表表示通过

    with_imports=True 时会额外把所有模块导入一遍（慢，一般不需要：
    页面注册时本来就会导入，导入失败早就崩了）

    打包（PyInstaller）后源码都在 exe 里，扫不到 .py，直接跳过。
    """
    if FROZEN:
        return []
    problems = []
    checked = 0
    for path in iter_sources():
        checked += 1
        rel = os.path.relpath(path, ROOT)
        for name, line in check_file(path):
            problems.append((rel, line, name))

    if with_imports:
        for mod in ("app.app", "app.config", "app.ncm", "app.player",
                    "app.queue_mgr", "app.lyrics", "app.rack", "app.covers",
                    "app.state",
                    "app.ui.frame", "app.ui.gl", "app.ui.widgets",
                    "app.pages.base", "app.pages.boot_page", "app.pages.login_page",
                    "app.pages.home_page", "app.pages.rack_page",
                    "app.pages.list_page", "app.pages.player_page"):
            try:
                __import__(mod)
            except Exception:
                problems.append((mod, 0, "导入失败: " +
                                 traceback.format_exc().strip().splitlines()[-1][:60]))

    if verbose:
        print(f"[自检] 扫描 {checked} 个文件，问题 {len(problems)} 个", flush=True)
        for rel, line, name in problems:
            print(f"  {rel}:{line}  未定义: {name}", flush=True)
    return problems
