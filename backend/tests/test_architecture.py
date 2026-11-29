"""AST-level architectural and OpenAPI contract invariants.

Pure static checks requiring no database session:
1. Acyclic module dependency graph (Tarjan SCCs of size 1 only).
2. Unidirectional layer DAG: core -> models -> schemas -> services -> routers.
3. No ``points_cache`` or ``SessionLocal`` imports/references inside ``app/routers/``.
4. No ``asyncio.run`` or ``asyncio.to_thread`` calls in ``app/``.
5. Every ``ErrorCode`` family appears in the OpenAPI schema.
6. ``EventVersionRead.snapshot``, ``/api/v1/events/points``, and ``external_links`` are typed in OpenAPI.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

from app.errors import CodedError, declared_codes
from app.main import app
from app.services.tweet_ingest import archive_zip

APP_ROOT = Path(__file__).resolve().parent.parent / "app"

LAYERS: dict[str, int] = {
    "app.core": 0,
    "app.models": 1,
    "app.schemas": 2,
    "app.services": 3,
    "app.routers": 4,
}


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


def test_no_asyncio_run_or_to_thread_in_app() -> None:
    banned = {"run", "to_thread"}
    offenders: list[tuple[str, int, str]] = []
    for mod, path in _discover_modules().items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "asyncio":
                for alias in node.names:
                    if alias.name in banned:
                        offenders.append((mod, node.lineno, alias.name))
            elif (
                isinstance(node, ast.Attribute)
                and node.attr in banned
                and isinstance(node.value, ast.Name)
                and node.value.id == "asyncio"
            ):
                offenders.append((mod, node.lineno, f"asyncio.{node.attr}"))
    assert offenders == [], f"Forbidden asyncio.run / asyncio.to_thread in app/: {offenders}"


def test_the_spec_lists_every_error_code_family() -> None:
    for mod in _discover_modules():
        importlib.import_module(mod)

    schemas = app.openapi()["components"]["schemas"]
    codes = set(schemas["ErrorCode"]["enum"])
    expected_codes = declared_codes(CodedError) | declared_codes(archive_zip.ArchiveIntakeError)
    assert expected_codes <= codes, (
        f"Missing from OpenAPI ErrorCode: {sorted(expected_codes - codes)}"
    )

    pending = list(CodedError.__subclasses__())
    seen: set[type[CodedError]] = set()
    while pending:
        cls = pending.pop()
        if cls in seen:
            continue
        seen.add(cls)
        subclasses = cls.__subclasses__()
        pending.extend(subclasses)
        if isinstance(cls.__dict__.get("code"), str):
            assert cls.code in codes, f"{cls.__name__}.code missing from ErrorCode"
        assert set(cls.instance_codes) <= codes, (
            f"{cls.__name__}.instance_codes missing from ErrorCode"
        )
        if not subclasses:
            has_code = isinstance(getattr(cls, "code", None), str) or bool(cls.instance_codes)
            assert has_code, f"Concrete CodedError {cls.__name__} defines no code or instance_codes"

    assert {
        "ambiguous_auth",
        "event_not_found",
        "invalid_token",
        "snapshot_url_too_long",
        "link_has_no_file",
        "upstream_unreadable",
        "lock_timeout",
        "read_quota_exceeded",
        "archive_no_tweets",
    } <= codes
    detail_ref = schemas["CodedErrorResponse"]["properties"]["detail"]["$ref"]
    detail_props = schemas[detail_ref.rsplit("/", 1)[1]]["properties"]
    assert detail_props["code"] == {"$ref": "#/components/schemas/ErrorCode"}
    assert "errors" in detail_props


def test_event_snapshot_and_points_are_typed_in_openapi() -> None:
    spec = app.openapi()
    schemas = spec["components"]["schemas"]
    snapshot_prop = schemas["EventVersionRead"]["properties"]["snapshot"]
    assert "$ref" in snapshot_prop, snapshot_prop
    snapshot_schema = schemas[snapshot_prop["$ref"].rsplit("/", 1)[1]]
    assert snapshot_schema.get("type") == "object"
    props = snapshot_schema.get("properties") or {}
    assert {"title", "coords", "sources", "tags", "conflicts", "proof", "proof_media"} <= set(props)
    assert snapshot_schema.get("additionalProperties") is not True

    points_schema = spec["paths"]["/api/v1/events/points"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    assert points_schema["type"] == "array"
    item_schema = points_schema["items"]
    assert item_schema["minItems"] == 6
    assert item_schema["maxItems"] == 6
    assert len(item_schema["prefixItems"]) == 6

    for schema_name in ("UserRead", "UserProfile", "OrganizationRead"):
        links_prop = schemas[schema_name]["properties"]["external_links"]
        assert links_prop == {"$ref": "#/components/schemas/ExternalLinksRead"}, (
            f"{schema_name}.external_links is not typed as ExternalLinksRead: {links_prop}"
        )
