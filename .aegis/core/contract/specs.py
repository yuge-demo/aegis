"""Spec document reading, format detection and $ref resolution (WP-C).

Supported mature standards (ADR-0006 — parse standards, don't invent an API
management platform):

  * OpenAPI 3.x (YAML or JSON) for rest_api / rpc / third_party contracts
  * JSON-Schema (draft-07-ish structural subset) for dto / message_event /
    file_format / rpc / third_party payloads
  * db_schema: a generic structural table/column document (dialect-agnostic)

Fail-closed: unreadable/unparseable documents return an error string (the
caller turns it into an UNKNOWN finding, never a PASS). Swagger 2.0 and
unrecognized shapes are detected and reported as unsupported, never guessed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover - environment BLOCKED path
    yaml = None

FORMAT_OPENAPI = "openapi"
FORMAT_SWAGGER2 = "swagger2"
FORMAT_JSON_SCHEMA = "json_schema"
FORMAT_DB_SCHEMA = "db_schema"
FORMAT_UNKNOWN = "unknown"

_SCHEMA_MARKERS = (
    "$schema", "type", "properties", "items", "enum", "required",
    "allOf", "anyOf", "oneOf",
)


def read_spec_file(path: Path) -> Tuple[Optional[Any], Optional[str]]:
    """(document, error). YAML safe_load covers JSON too (JSON ⊂ YAML)."""
    if yaml is None:
        return None, "PyYAML is not installed; cannot parse spec"
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"cannot read spec file: {exc}"
    from core.loader import safe_load_yaml, RegistryParseError
    try:
        doc = safe_load_yaml(text)
    except RegistryParseError as exc:
        return None, f"spec {exc.code}: {exc.message}"
    if doc is None:
        return None, "spec file is empty"
    return doc, None


def detect_format(doc: Any) -> str:
    """Classify a spec document. Never raises."""
    if not isinstance(doc, dict):
        return FORMAT_UNKNOWN
    if "openapi" in doc:
        ver = doc.get("openapi")
        if isinstance(ver, str) and ver.strip().startswith("3"):
            return FORMAT_OPENAPI
        return FORMAT_UNKNOWN  # unsupported OpenAPI major → fail-closed
    if "swagger" in doc:
        return FORMAT_SWAGGER2
    if "tables" in doc:
        return FORMAT_DB_SCHEMA
    if any(k in doc for k in _SCHEMA_MARKERS):
        return FORMAT_JSON_SCHEMA
    return FORMAT_UNKNOWN


class RefResolver:
    """Resolve INTERNAL JSON references (#/...) within one document.

    External refs (file/URL) and cycles are errors → the caller emits an
    UNKNOWN finding (fail-closed: an unresolved contract is never PASS).
    """

    def __init__(self, doc: Any):
        self.doc = doc

    def resolve(self, ref: Any, stack: Tuple[str, ...] = ()
                ) -> Tuple[Optional[Any], Optional[str]]:
        if not isinstance(ref, str) or not ref.startswith("#/"):
            return None, f"external or malformed $ref not supported: {ref!r}"
        if ref in stack:
            return None, f"cyclic $ref: {ref}"
        node: Any = self.doc
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict):
                if part not in node:
                    return None, f"unresolved $ref target: {ref}"
                node = node[part]
            elif isinstance(node, list):
                try:
                    node = node[int(part)]
                except (ValueError, IndexError):
                    return None, f"unresolved $ref target: {ref}"
            else:
                return None, f"unresolved $ref target: {ref}"
        return node, None
