"""ADR-0008：显式导入（含函数内的导入）不能让业务模块成环或倒向路由。"""
import ast
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"


def imports(source, package, modules):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            # from . import sibling、from package import module 同样形成模块依赖。
            for alias in node.names:
                child = f"{base}.{alias.name}"
                yield child if child in modules else base


def test_application_import_boundaries():
    modules = {
        ".".join(path.relative_to(APP.parent).with_suffix("").parts).removesuffix(".__init__"): path
        for path in APP.rglob("*.py")
    }
    graph = {}
    for name, path in modules.items():
        parent = name.rpartition(".")[0]
        package = name if path.name == "__init__.py" else parent
        deps = set(imports(path.read_text(encoding="utf-8"), package, modules))
        graph[name] = (deps & modules.keys()) - {name}
        layer = name.removeprefix("app.").partition(".")[0]
        if layer == "domain":
            forbidden = ("sqlalchemy", "fastapi", "starlette")
            for dep in deps:
                if dep.startswith("app."):
                    assert dep == "app.core.config" or dep == "app.domain" or dep.startswith("app.domain."), (name, dep)
        elif layer in ("core", "models", "utils"):
            forbidden = ("app.api", "app.services")
        elif layer == "services":
            forbidden = ("app.api",)
        else:
            continue
        for dep in deps:
            assert not any(dep == prefix or dep.startswith(prefix + ".") for prefix in forbidden), (name, dep)

    # prepare 会在失败时给出组成闭环的模块路径；不需要连接数据库或逐一 import。
    TopologicalSorter(graph).prepare()


def test_package_reexport_resolves_to_its_explicit_dependency():
    modules = {"app.domain", "app.domain.clock", "app.core.database"}
    assert set(imports("from .clock import Clock", "app.domain", modules)) == {"app.domain.clock"}
    assert set(imports("from ..core import database", "app.domain", modules)) == {"app.core.database"}
