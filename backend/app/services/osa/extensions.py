"""Helpers for splitting and merging OSA 0.5.0 ``osa_extensions`` JSONB payloads.

Third-party extension fields (``tool:key``) live at top level of ``osa_extensions``.
Passive standard OSA 0.5.0 fields that Vidit preserves without querying or editing live
under the reserved internal key ``"_osa"``, which cannot collide with OSA's
``^[a-z][a-z0-9_]*:`` extension pattern and is never emitted in exported documents.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from app.schemas.osa import OSA_EXT_KEY_PATTERN

INTERNAL_OSA_KEY = "_osa"

PRODUCER_TOOL = "vidit"
VERSION_NO_FIELD = f"{PRODUCER_TOOL}:version_no"
EXTENSION_SCHEMA_URL = (
    "https://raw.githubusercontent.com/vidithq/vidit/main/docs/osa-extension.schema.json"
)


def extract_extensions(obj: Mapping[str, Any]) -> dict[str, Any]:
    """Return every OSA extension field (``prefix:key``) carried by ``obj``, except the
    version number Vidit derives on export."""
    return {
        key: copy.deepcopy(value)
        for key, value in obj.items()
        if isinstance(key, str) and OSA_EXT_KEY_PATTERN.match(key) and key != VERSION_NO_FIELD
    }


def split_osa_extensions(
    raw: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split a stored ``osa_extensions`` mapping into ``(passive_osa, third_party)``."""
    if not isinstance(raw, Mapping):
        return {}, {}
    passive_raw = raw.get(INTERNAL_OSA_KEY)
    passive = dict(passive_raw) if isinstance(passive_raw, Mapping) else {}
    third_party = {
        key: value
        for key, value in raw.items()
        if isinstance(key, str) and OSA_EXT_KEY_PATTERN.match(key)
    }
    return passive, third_party


def build_osa_extensions(
    third_party: Mapping[str, Any],
    passive: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble a JSONB ``osa_extensions`` mapping from third-party keys and passive OSA fields."""
    result: dict[str, Any] = {
        key: copy.deepcopy(value)
        for key, value in third_party.items()
        if isinstance(key, str) and OSA_EXT_KEY_PATTERN.match(key)
    }
    if passive:
        result[INTERNAL_OSA_KEY] = copy.deepcopy(dict(passive))
    return result


def merge_extensions(
    extensions: Mapping[str, Any] | None, target: dict[str, Any]
) -> dict[str, Any]:
    """Copy valid ``prefix:key`` extension fields onto ``target`` without emitting ``_osa``."""
    if not isinstance(extensions, Mapping):
        return target
    for key, value in extensions.items():
        if isinstance(key, str) and OSA_EXT_KEY_PATTERN.match(key) and key not in target:
            target[key] = copy.deepcopy(value)
    return target
