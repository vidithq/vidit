"""AST-level architectural invariants for ``backend/app/``.

Pure static checks requiring no database session:
1. Acyclic module dependency graph (Tarjan SCCs of size 1 only).
2. Unidirectional layer DAG: core -> models -> schemas -> services -> routers.
3. No ``points_cache`` or ``SessionLocal`` imports/references inside ``app/routers/``.
4. No ``.with_for_update(...)`` calls in ``app/services/`` outside ``row_locks.py`` and queue claimers.
5. No raw ``nh3.clean`` calls outside ``app/services/sanitize.py``.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent / "app"

LAYERS: dict[str, int] = {
    "app.core": 0,
    "app.models": 1,
    "app.schemas": 2,
    "app.services": 3,
    "app.routers": 4,
}

WITH_FOR_UPDATE_ALLOWLIST = frozenset(
    {
        "app.services.row_locks",
        "app.services.archive_jobs",
        "app.services.bot",
        "app.services.notification_delivery",
    }
)


def _discover_modules() -> dict[str, Path]:
    modules: dict[str, Path] = {}
    for path in sorted(APP_ROOT.rglob("*.py")):
        parts = list(path.relative_to(APP_ROOT.parent).with_suffix("").parts)
        mod = ".".join(parts[:-1]) if parts[-1] == "__init__" else ".".join(parts)
        modules[mod] = path
    return modules


def _resolve_dependencies(mod: str, path: Path, modules: dict[str, Path]) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    is_pkg = path.name == "__init__.py"
    pkg_parts = mod.split(".") if is_pkg else mod.split(".")[:-1]
    deps: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                cur = alias.name
                while cur and cur not in modules:
                    cur = cur.rsplit(".", 1)[0] if "." in cur else ""
                if cur in modules and cur != mod:
                    deps.add(cur)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                keep = len(pkg_parts) - (node.level - 1)
                base_parts = pkg_parts[:keep]
                if node.module:
                    base_parts = [*base_parts, node.module]
                base = ".".join(base_parts)
            else:
                base = node.module or ""
            if not base.startswith("app"):
                continue
            for alias in node.names:
                candidate = f"{base}.{alias.name}" if base else alias.name
                if candidate in modules and candidate != mod:
                    deps.add(candidate)
                else:
                    cur = base
                    while cur and cur not in modules:
                        cur = cur.rsplit(".", 1)[0] if "." in cur else ""
                    if cur in modules and cur != mod:
                        deps.add(cur)
    return deps


def _build_import_graph() -> tuple[dict[str, Path], dict[str, set[str]]]:
    modules = _discover_modules()
    graph = {mod: _resolve_dependencies(mod, path, modules) for mod, path in modules.items()}
    return modules, graph


def _tarjan_sccs(graph: dict[str, set[str]]) -> list[list[str]]:
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for neighbor in sorted(graph[node]):
            if neighbor not in indices:
                strongconnect(neighbor)
                lowlink[node] = min(lowlink[node], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[node] = min(lowlink[node], indices[neighbor])

        if lowlink[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            sccs.append(component)

    for node in sorted(graph):
        if node not in indices:
            strongconnect(node)
    return sccs


def _layer_of(module_name: str) -> int | None:
    for prefix, rank in LAYERS.items():
        if module_name == prefix or module_name.startswith(prefix + "."):
            return rank
    return None


def test_no_import_cycles_across_app() -> None:
    _, graph = _build_import_graph()
    cycles = [sorted(scc) for scc in _tarjan_sccs(graph) if len(scc) > 1]
    assert cycles == [], f"Circular module imports detected: {cycles}"


def test_strict_unidirectional_layer_dag() -> None:
    _, graph = _build_import_graph()
    violations: list[tuple[str, str]] = []
    for src, dsts in graph.items():
        src_layer = _layer_of(src)
        if src_layer is None:
            continue
        for dst in sorted(dsts):
            dst_layer = _layer_of(dst)
            if dst_layer is not None and dst_layer > src_layer:
                violations.append((src, dst))
    assert violations == [], f"Reverse layer dependencies found: {violations}"


def test_routers_never_import_points_cache_or_session_local() -> None:
    modules = _discover_modules()
    forbidden = {"points_cache", "SessionLocal"}
    offenders: list[tuple[str, str]] = []
    for mod, path in modules.items():
        if mod != "app.routers" and not mod.startswith("app.routers."):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if any(alias.name in forbidden for alias in node.names):
                    offenders.append((mod, node.module or ""))
            elif isinstance(node, ast.Attribute) and node.attr in forbidden:
                offenders.append((mod, node.attr))
    assert offenders == [], f"Forbidden cache/session references in routers: {offenders}"


def test_with_for_update_restricted_to_row_locks_and_queue_claimers() -> None:
    modules = _discover_modules()
    offenders: list[tuple[str, int]] = []
    for mod, path in modules.items():
        if mod != "app.services" and not mod.startswith("app.services."):
            continue
        if mod in WITH_FOR_UPDATE_ALLOWLIST:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "with_for_update"
            ):
                offenders.append((mod, node.lineno))
    assert offenders == [], f"Unapproved .with_for_update() calls in services: {offenders}"


def test_raw_nh3_clean_restricted_to_sanitize() -> None:
    modules = _discover_modules()
    offenders: list[tuple[str, int]] = []
    for mod, path in modules.items():
        if mod == "app.services.sanitize":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "nh3":
                if any(alias.name == "clean" for alias in node.names):
                    offenders.append((mod, node.lineno))
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "clean"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "nh3"
            ):
                offenders.append((mod, node.lineno))
    assert offenders == [], f"Raw nh3.clean outside app.services.sanitize: {offenders}"
