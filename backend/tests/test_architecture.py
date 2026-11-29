"""AST-level architectural and test-hygiene invariants.

Pure static checks requiring no database session:
1. Acyclic module dependency graph (Tarjan SCCs of size 1 only).
2. Unidirectional layer DAG: core -> models -> schemas -> services -> routers.
3. No ``points_cache`` or ``SessionLocal`` imports/references inside ``app/routers/``.
4. No ``.with_for_update(...)`` calls in ``app/services/`` outside ``row_locks.py`` and
   ``notification_delivery.py``.
5. No raw ``nh3.clean`` calls outside ``app/services/sanitize.py``.
6. No ``asyncio.run`` or ``asyncio.to_thread`` calls in ``app/``.
7. No private (``_``-prefixed) imports from ``app.*`` in ``backend/scripts/``.
8. No duplicate ``(code, status_code)`` pairs on ``CodedError`` subclasses outside the
   explicit shared-vocabulary allowlist.
9. Every ``ErrorCode`` family appears in the OpenAPI schema.
10. No ``tests/**/test_*.py`` module imports another ``test_*.py`` module.
11. Shared root fixtures (``SHARED_ROOT_FIXTURES``) are defined only in ``tests/conftest.py``.
12. All ``id_str`` values across ``tests/ingest_contract/fixtures/**/body.json`` are
    globally unique.
"""

from __future__ import annotations

import ast
import importlib
import json
from collections import defaultdict
from pathlib import Path

from app.errors import CodedError, declared_codes
from app.main import app
from app.services.tweet_ingest import archive_zip

APP_ROOT = Path(__file__).resolve().parent.parent / "app"
SCRIPTS_ROOT = APP_ROOT.parent / "scripts"
TESTS_ROOT = APP_ROOT.parent / "tests"

SHARED_ROOT_FIXTURES = frozenset(
    {
        "admin_user",
        "author",
        "client",
        "conflict",
        "db",
        "free_tag",
        "fresh_invite",
        "live_limiter",
        "live_user",
        "low_read_quota",
        "make_conflict",
        "make_tag",
        "make_user",
        "regular_user",
        "retry_sleeps",
        "second_user",
        "sent_emails",
        "soft_deleted_user",
        "user_ids",
    }
)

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
        "app.services.notification_delivery",
    }
)

DUPLICATE_CODED_ERROR_ALLOWLIST = frozenset(
    {
        "invalid_state",
        "already_invited",
        "invite_not_found",
        "archive_too_large",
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


def test_scripts_never_import_private_app_symbols() -> None:
    offenders: list[tuple[str, int, str, str]] = []
    for path in sorted(SCRIPTS_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = str(path.relative_to(SCRIPTS_ROOT.parent))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (node.module == "app" or node.module.startswith("app."))
            ):
                for alias in node.names:
                    if alias.name.startswith("_"):
                        offenders.append((rel, node.lineno, node.module, alias.name))
    assert offenders == [], f"Private imports from app.* in scripts/: {offenders}"


def _class_literal_attr(node: ast.ClassDef, attr: str) -> str | int | None:
    for stmt in node.body:
        if isinstance(stmt, ast.Assign):
            targets = stmt.targets
            value = stmt.value
        elif isinstance(stmt, ast.AnnAssign):
            targets = [stmt.target]
            value = stmt.value
        else:
            continue
        if (
            value is not None
            and any(isinstance(t, ast.Name) and t.id == attr for t in targets)
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str | int)
        ):
            return value.value
    return None


def _import_aliases(
    mod: str, path: Path, tree: ast.Module
) -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
    is_pkg = path.name == "__init__.py"
    pkg_parts = mod.split(".") if is_pkg else mod.split(".")[:-1]
    symbol_map: dict[str, tuple[str, str]] = {}
    module_map: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                module_map[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                base_parts = pkg_parts[: len(pkg_parts) - node.level + 1]
                target_mod = (
                    ".".join([*base_parts, node.module]) if node.module else ".".join(base_parts)
                )
            else:
                target_mod = node.module or ""
            for alias in node.names:
                local = alias.asname or alias.name
                symbol_map[local] = (target_mod, alias.name)
    return symbol_map, module_map


def test_no_duplicate_coded_error_pairs_outside_allowlist() -> None:
    class_info: dict[tuple[str, str], tuple[list[tuple[str, str]], str | None, int | None]] = {}
    for mod, path in _discover_modules().items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        symbol_map, module_map = _import_aliases(mod, path, tree)
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases: list[tuple[str, str]] = []
            for base in node.bases:
                if isinstance(base, ast.Name):
                    bases.append(symbol_map.get(base.id, (mod, base.id)))
                elif isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
                    target_mod = module_map.get(base.value.id)
                    if target_mod:
                        bases.append((target_mod, base.attr))
            raw_code = _class_literal_attr(node, "code")
            raw_status = _class_literal_attr(node, "status_code")
            class_info[(mod, node.name)] = (
                bases,
                raw_code if isinstance(raw_code, str) else None,
                raw_status
                if isinstance(raw_status, int) and not isinstance(raw_status, bool)
                else None,
            )

    root = ("app.errors", "CodedError")
    is_coded_cache: dict[tuple[str, str], bool] = {root: True}

    def is_coded(cls_id: tuple[str, str]) -> bool:
        if cls_id in is_coded_cache:
            return is_coded_cache[cls_id]
        is_coded_cache[cls_id] = False
        info = class_info.get(cls_id)
        if info is None:
            return False
        res = any(is_coded(base) for base in info[0])
        is_coded_cache[cls_id] = res
        return res

    def resolve_status(cls_id: tuple[str, str]) -> int | None:
        info = class_info.get(cls_id)
        if info is None:
            return None
        if info[2] is not None:
            return info[2]
        for base in info[0]:
            st = resolve_status(base)
            if st is not None:
                return st
        return None

    seen_pairs: dict[tuple[str, int], list[str]] = defaultdict(list)
    for cls_id, (_bases, code, _status) in sorted(class_info.items()):
        if cls_id == root or not is_coded(cls_id) or code is None:
            continue
        status = resolve_status(cls_id)
        if status is not None:
            seen_pairs[(code, status)].append(f"{cls_id[0]}.{cls_id[1]}")

    duplicates = {
        pair: classes
        for pair, classes in seen_pairs.items()
        if len(classes) > 1 and pair[0] not in DUPLICATE_CODED_ERROR_ALLOWLIST
    }
    assert duplicates == {}, f"Duplicate (code, status_code) CodedError classes: {duplicates}"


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


def _is_fixture_decorator(decorator: ast.expr) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(target, ast.Name):
        return target.id == "fixture"
    if isinstance(target, ast.Attribute):
        return target.attr == "fixture"
    return False


def _has_test_segment(dotted: str) -> bool:
    return any(part.startswith("test_") for part in dotted.split("."))


def test_tests_never_import_other_test_modules() -> None:
    violations: list[str] = []
    for path in sorted(TESTS_ROOT.rglob("test_*.py")):
        rel = path.relative_to(APP_ROOT.parent)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if (
                        alias.name.startswith("tests.") and _has_test_segment(alias.name)
                    ) or alias.name.split(".")[0].startswith("test_"):
                        violations.append(f"{rel}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                in_tests = node.level > 0 or mod == "tests" or mod.startswith("tests.")
                if (in_tests and _has_test_segment(mod)) or (
                    node.level == 0 and mod.split(".")[0].startswith("test_")
                ):
                    violations.append(f"{rel}:{node.lineno}: from {mod} import ...")
                elif in_tests:
                    for alias in node.names:
                        if alias.name.startswith("test_"):
                            violations.append(
                                f"{rel}:{node.lineno}: from {'.' * node.level}{mod} import {alias.name}"
                            )
    assert violations == [], f"Cross-test-module imports found: {violations}"


def test_shared_fixtures_live_in_root_conftest_only() -> None:
    root_conftest = TESTS_ROOT / "conftest.py"
    violations: list[str] = []
    for path in sorted(TESTS_ROOT.rglob("*.py")):
        if path == root_conftest:
            continue
        rel = path.relative_to(APP_ROOT.parent)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in SHARED_ROOT_FIXTURES
                and any(_is_fixture_decorator(dec) for dec in node.decorator_list)
            ):
                violations.append(f"{rel}:{node.lineno}: {node.name}")
    assert violations == [], f"Duplicate shared fixture definitions: {violations}"


def _walk_tweet_ids(obj: object) -> list[str]:
    found: list[str] = []
    if isinstance(obj, dict):
        raw = obj.get("id_str")
        if isinstance(raw, str):
            found.append(raw)
        for value in obj.values():
            found.extend(_walk_tweet_ids(value))
    elif isinstance(obj, list):
        for value in obj:
            found.extend(_walk_tweet_ids(value))
    return found


def test_ingest_contract_fixture_tweet_ids_are_globally_unique() -> None:
    seen: dict[str, Path] = {}
    collisions: list[str] = []
    fixtures_root = TESTS_ROOT / "ingest_contract" / "fixtures"
    for path in sorted(fixtures_root.rglob("body.json")):
        rel = path.relative_to(fixtures_root)
        payload = json.loads(path.read_text(encoding="utf-8"))
        for tweet_id in _walk_tweet_ids(payload):
            previous = seen.get(tweet_id)
            if previous is not None:
                collisions.append(f"{tweet_id}: {previous} vs {rel}")
            else:
                seen[tweet_id] = rel
    assert len(seen) > 0
    assert collisions == [], f"Colliding ingest_contract fixture id_str values: {collisions}"
