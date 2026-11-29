"""Breaking-change detection between previous/current contract specs (WP-C).

Three diff engines over mature standards (ADR-0006):

  diff_openapi     OpenAPI 3.x: removed paths/operations/parameters/media
                   types/status codes, request-side required additions &
                   property removals, response-side narrowing.
  diff_schema      JSON-Schema structural subset: removed properties, added
                   required, type changes, enum narrowing, additionalProperties
                   tightening, bound narrowing; recursive with pointer paths.
  diff_db_schema   generic table/column document: dropped tables/columns,
                   type narrowing (dialect-agnostic type families), nullable
                   tightening, NOT-NULL column additions without default.

Every Change carries a classification:
  BREAKING    affects declared consumers → blocking finding
  ADDITIVE    backward-compatible growth → informational finding
  RELAXATION  backward-compatible loosening → informational finding
  UNKNOWN     indeterminate → UNKNOWN finding (fail-closed, never dropped,
              never silently treated as compatible)

Scope limits are deliberate (documented in ADR-0006): Swagger 2.0, external
$ref, composition keywords (allOf/anyOf/oneOf/not) and unparseable types are
UNKNOWN, not guessed. Identical subtrees short-circuit before any limit applies.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

from .specs import (
    FORMAT_DB_SCHEMA,
    FORMAT_JSON_SCHEMA,
    FORMAT_OPENAPI,
    FORMAT_SWAGGER2,
    FORMAT_UNKNOWN,
    RefResolver,
    detect_format,
)

BREAKING = "breaking"
ADDITIVE = "additive"
RELAXATION = "relaxation"
UNKNOWN = "unknown"

_MAX_DEPTH = 40
_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head",
                 "patch", "trace")
_COMPOSITION = ("allOf", "anyOf", "oneOf", "not")
_ANNOTATIONS = ("title", "description", "example", "examples", "default",
                "deprecated", "readOnly", "writeOnly", "$comment")


@dataclass(frozen=True)
class Change:
    change_type: str
    location: str
    message: str
    classification: str  # BREAKING | ADDITIVE | RELAXATION | UNKNOWN


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _fmt(v: Any) -> str:
    try:
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return repr(v)


# ---------------------------------------------------------------------------
# JSON-Schema structural diff
# ---------------------------------------------------------------------------

def _dereference(node: Any, resolver: RefResolver, pointer: str,
                 stack: Tuple[str, ...], out: List[Change]
                 ) -> Tuple[Any, bool, Tuple[str, ...]]:
    """Resolve a $ref node (chained refs included). Returns
    (node, ok, consumed_stack); on failure emits UNKNOWN."""
    seen = tuple(stack)
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        resolved, err = resolver.resolve(ref, seen)
        if err is not None:
            out.append(Change(
                "ref_unresolved", pointer,
                f"cannot resolve $ref {ref!r}: {err}; compatibility "
                f"indeterminate", UNKNOWN))
            return None, False, seen
        seen = seen + (ref,)
        node = resolved
    return node, True, seen


def diff_schema(prev: Any, cur: Any, *, side: str = "neutral",
                pointer: str = "", rp: Optional[RefResolver] = None,
                rc: Optional[RefResolver] = None,
                depth: int = 0,
                ref_stack: Tuple[str, ...] = ()) -> List[Change]:
    """Diff two JSON-Schema nodes. side ∈ {request, response, neutral}.

    Request/neutral: adding required is breaking, removing required relaxes.
    Response: removing required breaks the presence guarantee, adding it is
    additive. Property removal is breaking on every side (consumers lose
    data); property addition is additive.
    """
    out: List[Change] = []
    if depth > _MAX_DEPTH:
        out.append(Change("depth_exceeded", pointer or "(root)",
                          "schema nesting exceeds the deterministic diff "
                          "limit; compatibility indeterminate", UNKNOWN))
        return out
    # Dereference BEFORE the equality short-circuit: identical $ref strings
    # on both sides may point at changed schemas (fail-open otherwise).
    # Per-side stacks: the same ref string in two documents is not a cycle.
    stack_p = stack_c = ref_stack
    if rp is not None:
        prev, ok, stack_p = _dereference(prev, rp, pointer, stack_p, out)
        if not ok:
            return out
    elif isinstance(prev, dict) and "$ref" in prev:
        out.append(Change(
            "ref_unresolved", pointer or "(root)",
            f"$ref {prev['$ref']!r} without document context; "
            f"compatibility indeterminate", UNKNOWN))
        return out
    if rc is not None:
        cur, ok, stack_c = _dereference(cur, rc, pointer, stack_c, out)
        if not ok:
            return out
    elif isinstance(cur, dict) and "$ref" in cur:
        out.append(Change(
            "ref_unresolved", pointer or "(root)",
            f"$ref {cur['$ref']!r} without document context; "
            f"compatibility indeterminate", UNKNOWN))
        return out
    ref_stack = stack_p + tuple(r for r in stack_c if r not in stack_p)
    if prev == cur:
        return out
    if not isinstance(prev, dict) or not isinstance(cur, dict):
        out.append(Change(
            "schema_shape_changed", pointer or "(root)",
            f"schema node shape changed ({type(prev).__name__} -> "
            f"{type(cur).__name__}); compatibility indeterminate", UNKNOWN))
        return out

    def sub(key: str) -> str:
        return f"{pointer}.{key}" if pointer else key

    # Composition keywords: indeterminate semantics → UNKNOWN, but keep
    # diffing the knowable sibling keywords (never drop certain changes).
    comp = [k for k in _COMPOSITION if k in prev or k in cur]
    if comp:
        out.append(Change(
            "composition_unsupported", pointer or "(root)",
            f"composition keyword(s) {', '.join(comp)} present; "
            f"allOf/anyOf/oneOf/not semantics are not deterministically "
            f"diffed — compatibility indeterminate", UNKNOWN))

    # type
    def types(node: dict) -> Optional[set]:
        t = node.get("type")
        if isinstance(t, str):
            return {t}
        if isinstance(t, list):
            return {str(x) for x in t}
        return None

    tp, tc = types(prev), types(cur)
    if tp != tc:
        loc = sub("type")
        if tp is None:
            out.append(Change("type_added", loc,
                              f"type constraint added {_fmt(sorted(tc or ()))} "
                              f"(was untyped) — narrows the contract",
                              BREAKING))
        elif tc is None:
            out.append(Change("type_removed", loc,
                              "type constraint removed — widens the contract",
                              ADDITIVE))
        elif tp < tc:
            out.append(Change("type_widened", loc,
                              f"allowed types widened {_fmt(sorted(tp))} -> "
                              f"{_fmt(sorted(tc))}", ADDITIVE))
        elif tc < tp:
            out.append(Change("type_narrowed", loc,
                              f"allowed types narrowed {_fmt(sorted(tp))} -> "
                              f"{_fmt(sorted(tc))}", BREAKING))
        else:
            out.append(Change("type_changed", loc,
                              f"type changed {_fmt(sorted(tp))} -> "
                              f"{_fmt(sorted(tc))}", BREAKING))

    # properties
    pp = prev.get("properties")
    pc = cur.get("properties")
    if isinstance(pp, dict) or isinstance(pc, dict):
        pp = pp if isinstance(pp, dict) else {}
        pc = pc if isinstance(pc, dict) else {}
        for name in sorted(set(pp) - set(pc)):
            out.append(Change(
                "property_removed", sub(f"properties[{name}]"),
                f"property {name!r} removed — consumers lose this field",
                BREAKING))
        for name in sorted(set(pc) - set(pp)):
            out.append(Change(
                "property_added", sub(f"properties[{name}]"),
                f"property {name!r} added (additive)", ADDITIVE))
        for name in sorted(set(pp) & set(pc)):
            out.extend(diff_schema(
                pp[name], pc[name], side=side,
                pointer=sub(f"properties[{name}]"), rp=rp, rc=rc,
                depth=depth + 1, ref_stack=ref_stack))

    # required
    def req(node: dict) -> Optional[set]:
        r = node.get("required")
        if r is None:
            return set()
        if isinstance(r, list) and all(isinstance(x, str) for x in r):
            return set(r)
        return None

    rp_set, rc_set = req(prev), req(cur)
    if rp_set is None or rc_set is None:
        out.append(Change("required_shape_invalid", sub("required"),
                          "'required' is not a list of strings; "
                          "compatibility indeterminate", UNKNOWN))
    else:
        for name in sorted(rc_set - rp_set):
            if side == "response":
                out.append(Change(
                    "required_added", sub("required"),
                    f"response field {name!r} now guaranteed (additive)",
                    ADDITIVE))
            else:
                out.append(Change(
                    "required_added", sub("required"),
                    f"field {name!r} became required — existing consumers "
                    f"may not send it", BREAKING))
        for name in sorted(rp_set - rc_set):
            if side == "response":
                out.append(Change(
                    "required_removed", sub("required"),
                    f"response field {name!r} no longer guaranteed — "
                    f"consumers relying on its presence may break",
                    BREAKING))
            else:
                out.append(Change(
                    "required_removed", sub("required"),
                    f"field {name!r} no longer required (relaxation)",
                    RELAXATION))

    # enum
    if "enum" in prev or "enum" in cur:
        ep, ec = prev.get("enum"), cur.get("enum")
        if not isinstance(ep, list) or not isinstance(ec, list):
            out.append(Change("enum_shape_invalid", sub("enum"),
                              "'enum' missing or not a list on one side; "
                              "compatibility indeterminate", UNKNOWN))
        else:
            sp = {_fmt(v) for v in ep}
            sc = {_fmt(v) for v in ec}
            for v in sorted(sp - sc):
                out.append(Change(
                    "enum_value_removed", sub("enum"),
                    f"enum value {v} removed — consumers using it break",
                    BREAKING))
            for v in sorted(sc - sp):
                out.append(Change(
                    "enum_value_added", sub("enum"),
                    f"enum value {v} added (additive)", ADDITIVE))

    # items (array element schema)
    if "items" in prev or "items" in cur:
        ip, ic = prev.get("items"), cur.get("items")
        if ip is None and ic is not None:
            out.append(Change("items_schema_added", sub("items"),
                              "array element schema added (additive)",
                              ADDITIVE))
        elif ip is not None and ic is None:
            out.append(Change("items_schema_removed", sub("items"),
                              "array element schema removed — narrows the "
                              "contract", BREAKING))
        elif ip is not None and ic is not None:
            out.extend(diff_schema(ip, ic, side=side, pointer=sub("items"),
                                   rp=rp, rc=rc, depth=depth + 1,
                                   ref_stack=ref_stack))

    # additionalProperties (absent == true per JSON-Schema default)
    ap = prev.get("additionalProperties", True)
    ac = cur.get("additionalProperties", True)
    if ap != ac:
        loc = sub("additionalProperties")
        if ap is True and ac is False:
            out.append(Change("additional_properties_narrowed", loc,
                              "additional properties forbidden — consumers "
                              "sending extra fields break", BREAKING))
        elif ap is False and ac is True:
            out.append(Change("additional_properties_widened", loc,
                              "additional properties allowed (widening)",
                              ADDITIVE))
        elif isinstance(ap, dict) and ac is False:
            out.append(Change("additional_properties_narrowed", loc,
                              "additional properties forbidden (was a "
                              "schema) — narrowing", BREAKING))
        elif ap is False and isinstance(ac, dict):
            out.append(Change("additional_properties_widened", loc,
                              "additional properties now schema-constrained "
                              "(were forbidden) — widening", ADDITIVE))
        elif ap is True and isinstance(ac, dict):
            out.append(Change("additional_properties_narrowed", loc,
                              "additional properties now schema-constrained "
                              "(were unrestricted) — narrowing", BREAKING))
        elif isinstance(ap, dict) and ac is True:
            out.append(Change("additional_properties_widened", loc,
                              "additional properties unrestricted (were "
                              "schema-constrained) — widening", ADDITIVE))
        elif isinstance(ap, dict) and isinstance(ac, dict):
            out.extend(diff_schema(ap, ac, side=side, pointer=loc,
                                   rp=rp, rc=rc, depth=depth + 1,
                                   ref_stack=ref_stack))

    # numeric/string bounds
    for key, tighter_when in (("maxLength", "smaller"),
                              ("minLength", "larger"),
                              ("maximum", "smaller"),
                              ("minimum", "larger")):
        vp, vc = prev.get(key), cur.get(key)
        if vp == vc:
            continue
        loc = sub(key)
        if vp is None:
            out.append(Change(f"{key}_added", loc,
                              f"{key}={_fmt(vc)} constraint added — "
                              f"narrowing", BREAKING))
        elif vc is None:
            out.append(Change(f"{key}_removed", loc,
                              f"{key} constraint removed — widening",
                              ADDITIVE))
        elif not _is_num(vp) or not _is_num(vc):
            out.append(Change(f"{key}_invalid", loc,
                              f"{key} is not numeric on one side; "
                              f"compatibility indeterminate", UNKNOWN))
        else:
            narrowed = vc < vp if tighter_when == "smaller" else vc > vp
            if narrowed:
                out.append(Change(f"{key}_narrowed", loc,
                                  f"{key} {_fmt(vp)} -> {_fmt(vc)} — "
                                  f"narrowing", BREAKING))
            else:
                out.append(Change(f"{key}_widened", loc,
                                  f"{key} {_fmt(vp)} -> {_fmt(vc)} — "
                                  f"widening", ADDITIVE))

    # indeterminate keyword changes
    for key in ("pattern", "format"):
        vp, vc = prev.get(key), cur.get(key)
        if vp != vc:
            out.append(Change(
                f"{key}_changed", sub(key),
                f"{key} changed {_fmt(vp)} -> {_fmt(vc)}; implication for "
                f"existing values is indeterminate", UNKNOWN))

    # nullable (OpenAPI 3.0 style; absent == false)
    np_ = bool(prev.get("nullable", False))
    nc = bool(cur.get("nullable", False))
    if np_ != nc:
        loc = sub("nullable")
        if np_ and not nc:
            out.append(Change("nullable_tightened", loc,
                              "null no longer allowed — narrowing", BREAKING))
        else:
            out.append(Change("nullable_widened", loc,
                              "null now allowed (widening)", ADDITIVE))
    return out


# ---------------------------------------------------------------------------
# OpenAPI 3.x diff
# ---------------------------------------------------------------------------

def _diff_parameters(prev: Any, cur: Any, pointer: str,
                     rp: RefResolver, rc: RefResolver) -> List[Change]:
    out: List[Change] = []
    if not isinstance(prev, list) or not isinstance(cur, list):
        if prev != cur:
            out.append(Change("parameters_shape_invalid", pointer,
                              "parameters is not a list on one side; "
                              "compatibility indeterminate", UNKNOWN))
        return out

    def key(p: Any) -> Optional[Tuple[str, str]]:
        if isinstance(p, dict) and isinstance(p.get("name"), str) \
                and isinstance(p.get("in"), str):
            return p["name"], p["in"]
        return None

    kp = {key(p): p for p in prev}
    kc = {key(p): p for p in cur}
    if None in kp or None in kc:
        out.append(Change("parameters_shape_invalid", pointer,
                          "parameter without name/in; compatibility "
                          "indeterminate", UNKNOWN))
    for k in sorted(set(kp) - set(kc), key=lambda x: (x or ("", ""))):
        if k is None:
            continue
        out.append(Change(
            "parameter_removed", f"{pointer}[{k[1]}:{k[0]}]",
            f"{k[1]} parameter {k[0]!r} removed — consumers sending it "
            f"may break", BREAKING))
    for k in sorted(set(kc) - set(kp), key=lambda x: (x or ("", ""))):
        if k is None:
            continue
        p = kc[k]
        if p.get("required") is True:
            out.append(Change(
                "parameter_added_required", f"{pointer}[{k[1]}:{k[0]}]",
                f"required {k[1]} parameter {k[0]!r} added — existing "
                f"consumers do not send it", BREAKING))
        else:
            out.append(Change(
                "parameter_added", f"{pointer}[{k[1]}:{k[0]}]",
                f"optional {k[1]} parameter {k[0]!r} added (additive)",
                ADDITIVE))
    for k in sorted(set(kp) & set(kc), key=lambda x: (x or ("", ""))):
        if k is None:
            continue
        pp, pc = kp[k], kc[k]
        loc = f"{pointer}[{k[1]}:{k[0]}]"
        if pp.get("required") is not True and pc.get("required") is True:
            out.append(Change("parameter_required_added", loc,
                              f"{k[1]} parameter {k[0]!r} became required",
                              BREAKING))
        elif pp.get("required") is True and pc.get("required") is not True:
            out.append(Change("parameter_required_removed", loc,
                              f"{k[1]} parameter {k[0]!r} no longer "
                              f"required (relaxation)", RELAXATION))
        out.extend(diff_schema(pp.get("schema"), pc.get("schema"),
                               side="request", pointer=loc + ".schema",
                               rp=rp, rc=rc))
    return out


def _diff_content(prev: Any, cur: Any, pointer: str, side: str,
                  rp: RefResolver, rc: RefResolver) -> List[Change]:
    out: List[Change] = []
    pp = prev if isinstance(prev, dict) else {}
    pc = cur if isinstance(cur, dict) else {}
    for media in sorted(set(pp) - set(pc)):
        out.append(Change(
            f"{side}_media_type_removed", f"{pointer}[{media}]",
            f"{side} media type {media!r} removed", BREAKING))
    for media in sorted(set(pc) - set(pp)):
        out.append(Change(
            f"{side}_media_type_added", f"{pointer}[{media}]",
            f"{side} media type {media!r} added (additive)", ADDITIVE))
    for media in sorted(set(pp) & set(pc)):
        sp = pp[media].get("schema") if isinstance(pp[media], dict) else None
        sc = pc[media].get("schema") if isinstance(pc[media], dict) else None
        out.extend(diff_schema(sp, sc, side=side,
                               pointer=f"{pointer}[{media}].schema",
                               rp=rp, rc=rc))
    return out


def _diff_operation(prev: dict, cur: dict, pointer: str,
                    rp: RefResolver, rc: RefResolver) -> List[Change]:
    out: List[Change] = []
    if "parameters" in prev or "parameters" in cur:
        out.extend(_diff_parameters(prev.get("parameters", []),
                                    cur.get("parameters", []),
                                    pointer + ".parameters", rp, rc))
    # requestBody
    bp, bc = prev.get("requestBody"), cur.get("requestBody")
    if bp is not None or bc is not None:
        loc = pointer + ".requestBody"
        if bp is None:
            required = isinstance(bc, dict) and bc.get("required") is True
            out.append(Change(
                "request_body_added", loc,
                "request body added"
                + (" and required" if required else " (optional)"),
                BREAKING if required else ADDITIVE))
        elif bc is None:
            out.append(Change("request_body_removed", loc,
                              "request body removed — consumers sending it "
                              "may break", BREAKING))
        elif isinstance(bp, dict) and isinstance(bc, dict):
            out.extend(_diff_content(bp.get("content"), bc.get("content"),
                                     loc + ".content", "request", rp, rc))
        else:
            out.append(Change("request_body_shape_invalid", loc,
                              "requestBody is not a mapping on one side; "
                              "compatibility indeterminate", UNKNOWN))
    # responses
    sp = prev.get("responses")
    sc = cur.get("responses")
    sp = sp if isinstance(sp, dict) else {}
    sc = sc if isinstance(sc, dict) else {}
    for code in sorted(set(sp) - set(sc)):
        out.append(Change("response_status_removed",
                          f"{pointer}.responses[{code}]",
                          f"response status {code!r} removed", BREAKING))
    for code in sorted(set(sc) - set(sp)):
        out.append(Change("response_status_added",
                          f"{pointer}.responses[{code}]",
                          f"response status {code!r} added (additive)",
                          ADDITIVE))
    for code in sorted(set(sp) & set(sc)):
        rp_item = sp[code] if isinstance(sp[code], dict) else {}
        rc_item = sc[code] if isinstance(sc[code], dict) else {}
        out.extend(_diff_content(
            rp_item.get("content"), rc_item.get("content"),
            f"{pointer}.responses[{code}].content", "response", rp, rc))
    return out


def diff_openapi(prev: Any, cur: Any) -> List[Change]:
    """Diff two OpenAPI 3.x documents (paths/operations level + schemas)."""
    out: List[Change] = []
    if not isinstance(prev, dict) or not isinstance(cur, dict):
        return [Change("openapi_shape_invalid", "(root)",
                       "OpenAPI document is not a mapping on one side; "
                       "compatibility indeterminate", UNKNOWN)]
    rp, rc = RefResolver(prev), RefResolver(cur)
    pp = prev.get("paths")
    pc = cur.get("paths")
    if not isinstance(pp, dict) or not isinstance(pc, dict):
        return [Change("openapi_paths_missing", "paths",
                       "OpenAPI document has no 'paths' mapping on one "
                       "side; compatibility indeterminate", UNKNOWN)]
    for path in sorted(set(pp) - set(pc)):
        out.append(Change("path_removed", f"paths[{path}]",
                          f"API path {path!r} removed — consumers calling "
                          f"it break", BREAKING))
    for path in sorted(set(pc) - set(pp)):
        out.append(Change("path_added", f"paths[{path}]",
                          f"API path {path!r} added (additive)", ADDITIVE))
    for path in sorted(set(pp) & set(pc)):
        ip = pp[path] if isinstance(pp[path], dict) else {}
        ic = pc[path] if isinstance(pc[path], dict) else {}
        base = f"paths[{path}]"
        if "parameters" in ip or "parameters" in ic:
            out.extend(_diff_parameters(ip.get("parameters", []),
                                        ic.get("parameters", []),
                                        base + ".parameters", rp, rc))
        for method in _HTTP_METHODS:
            if method in ip and method not in ic:
                out.append(Change(
                    "operation_removed", f"{base}.{method}",
                    f"operation {method.upper()} {path} removed — consumers "
                    f"calling it break", BREAKING))
            elif method in ic and method not in ip:
                out.append(Change(
                    "operation_added", f"{base}.{method}",
                    f"operation {method.upper()} {path} added (additive)",
                    ADDITIVE))
            elif method in ip and method in ic:
                op_p = ip[method] if isinstance(ip[method], dict) else {}
                op_c = ic[method] if isinstance(ic[method], dict) else {}
                out.extend(_diff_operation(op_p, op_c, f"{base}.{method}",
                                           rp, rc))
    return out


# ---------------------------------------------------------------------------
# db_schema diff (generic, dialect-agnostic)
# ---------------------------------------------------------------------------

_INT_RANK = {"tinyint": 1, "smallint": 2, "mediumint": 3,
             "int": 4, "integer": 4, "bigint": 5}
_STRING_CAP = {"tinytext": 255, "text": 65535,
               "mediumtext": 16777215, "longtext": 4294967295}
_BINARY_CAP = {"tinyblob": 255, "blob": 65535,
               "mediumblob": 16777215, "longblob": 4294967295}
_TYPE_RE = re.compile(
    r"^\s*([a-zA-Z_][a-zA-Z0-9_ ]*?)\s*(?:\(\s*(\d+)\s*"
    r"(?:,\s*(\d+)\s*)?\))?\s*$")


def _parse_db_type(text: Any) -> Optional[Tuple[str, str, tuple]]:
    """(family, base, capacity) for a generic SQL type, else None (unknown).

    Families: integer / exact_numeric / approx_numeric / string / binary /
    datetime / time / year / boolean / json / uuid. Dialect-specific types
    that cannot be classified return None → UNKNOWN change (fail-closed).
    """
    if not isinstance(text, str):
        return None
    m = _TYPE_RE.match(text)
    if not m:
        return None
    base = m.group(1).lower().strip()
    n = int(m.group(2)) if m.group(2) else None
    s = int(m.group(3)) if m.group(3) else None
    if base in _INT_RANK:
        return "integer", base, (_INT_RANK[base],)
    if base in ("bool", "boolean"):
        return "boolean", base, ()
    if base in ("decimal", "numeric", "dec"):
        p = n if n is not None else 10
        sc = s if s is not None else 0
        if sc > p:
            return None
        return "exact_numeric", base, (p - sc, sc)
    if base == "float":
        return "approx_numeric", base, (1,)
    if base in ("double", "double precision"):
        return "approx_numeric", "double", (2,)
    if base in ("char", "character", "varchar", "character varying"):
        b = "char" if base in ("char", "character") else "varchar"
        return "string", b, (n,)  # None length → indeterminate comparisons
    if base in _STRING_CAP:
        return "string", base, (_STRING_CAP[base],)
    if base in ("binary", "varbinary"):
        return "binary", base, (n,)
    if base in _BINARY_CAP:
        return "binary", base, (_BINARY_CAP[base],)
    if base == "date":
        return "datetime", "date", (1,)
    if base == "datetime":
        return "datetime", "datetime", (2,)
    if base == "timestamp":
        return "datetime", "timestamp", (2,)
    if base == "time":
        return "time", base, ()
    if base == "year":
        return "year", base, ()
    if base in ("json", "jsonb"):
        return "json", base, ()
    if base == "uuid":
        return "uuid", base, ()
    return None


def _compare_db_type(old: str, new: str) -> Tuple[str, str]:
    """(classification, detail) for a column type change."""
    if old.strip().lower() == new.strip().lower():
        return ADDITIVE, "identical"  # caller short-circuits; safety net
    po, pn = _parse_db_type(old), _parse_db_type(new)
    if po is None or pn is None:
        return UNKNOWN, (f"type {old!r} -> {new!r} cannot be classified "
                         f"deterministically")
    fo, bo, co = po
    fn, bn, cn = pn
    if fo != fn:
        return BREAKING, f"type family {fo} -> {fn}"
    if fo == "integer" or fo == "approx_numeric":
        if cn[0] < co[0]:
            return BREAKING, f"capacity narrowed {old!r} -> {new!r}"
        if cn[0] > co[0]:
            return ADDITIVE, f"capacity widened {old!r} -> {new!r}"
        return ADDITIVE, "equivalent capacity"
    if fo == "exact_numeric":
        if cn[0] < co[0] or cn[1] < co[1]:
            return BREAKING, (f"precision/scale narrowed {old!r} -> "
                              f"{new!r}")
        if cn[0] > co[0] or cn[1] > co[1]:
            return ADDITIVE, f"precision/scale widened {old!r} -> {new!r}"
        return ADDITIVE, "equivalent precision"
    if fo in ("string", "binary"):
        if co[0] is None or cn[0] is None:
            return UNKNOWN, (f"unbounded length on one side ({old!r} -> "
                             f"{new!r}); narrowing indeterminate")
        if cn[0] < co[0]:
            return BREAKING, f"length narrowed {old!r} -> {new!r}"
        if cn[0] > co[0]:
            return ADDITIVE, f"length widened {old!r} -> {new!r}"
        if bo != bn:
            return BREAKING, f"base type changed {bo} -> {bn}"
        return ADDITIVE, "equivalent length"
    if fo == "datetime":
        if {bo, bn} == {"datetime", "timestamp"}:
            return UNKNOWN, ("datetime <-> timestamp has dialect-dependent "
                             "timezone semantics; indeterminate")
        if cn[0] < co[0]:
            return BREAKING, f"temporal precision narrowed {old!r} -> {new!r}"
        if cn[0] > co[0]:
            return ADDITIVE, f"temporal precision widened {old!r} -> {new!r}"
        return ADDITIVE, "equivalent temporal type"
    if fo == "json":
        if bo != bn:
            return UNKNOWN, f"{bo} -> {bn} semantics differ; indeterminate"
        return ADDITIVE, "identical"
    # boolean / time / year: same family+base means equal (short-circuited)
    return BREAKING, f"type changed {old!r} -> {new!r}"


def _tables_map(doc: Any) -> Tuple[Optional[dict], Optional[str]]:
    if not isinstance(doc, dict) or not isinstance(doc.get("tables"), list):
        return None, "db_schema spec must contain a 'tables' list"
    out: dict = {}
    for t in doc["tables"]:
        if not isinstance(t, dict) or not isinstance(t.get("name"), str) \
                or not t["name"].strip():
            return None, "db_schema table without a name"
        key = t["name"].strip().lower()
        if key in out:
            return None, f"duplicate table name {t['name']!r}"
        cols = t.get("columns", [])
        if not isinstance(cols, list):
            return None, f"table {t['name']!r}: columns must be a list"
        out[key] = t
    return out, None


def diff_db_schema(prev: Any, cur: Any) -> List[Change]:
    """Diff two generic db_schema documents (tables/columns/types)."""
    out: List[Change] = []
    tp, err_p = _tables_map(prev)
    tc, err_c = _tables_map(cur)
    if tp is None or tc is None:
        return [Change("db_spec_malformed", "tables",
                       f"db_schema spec malformed: {err_p or err_c}; "
                       f"compatibility indeterminate", UNKNOWN)]
    for name in sorted(set(tp) - set(tc)):
        out.append(Change("table_removed", f"tables[{tp[name]['name']}]",
                          f"table {tp[name]['name']!r} dropped — consumers "
                          f"reading it break", BREAKING))
    for name in sorted(set(tc) - set(tp)):
        out.append(Change("table_added", f"tables[{tc[name]['name']}]",
                          f"table {tc[name]['name']!r} added (additive)",
                          ADDITIVE))
    for name in sorted(set(tp) & set(tc)):
        tname = tp[name]["name"]
        base = f"tables[{tname}].columns"

        def cols_map(t: dict) -> Tuple[Optional[dict], Optional[str]]:
            m: dict = {}
            for c in t.get("columns", []):
                if not isinstance(c, dict) \
                        or not isinstance(c.get("name"), str) \
                        or not c["name"].strip() \
                        or not isinstance(c.get("type"), str) \
                        or not c["type"].strip():
                    return None, (f"table {tname}: column needs non-empty "
                                  f"name and type")
                k = c["name"].strip().lower()
                if k in m:
                    return None, f"table {tname}: duplicate column {c['name']!r}"
                m[k] = c
            return m, None

        cp, e1 = cols_map(tp[name])
        cc, e2 = cols_map(tc[name])
        if cp is None or cc is None:
            out.append(Change("db_spec_malformed", base,
                              f"db_schema spec malformed: {e1 or e2}; "
                              f"compatibility indeterminate", UNKNOWN))
            continue
        for cname in sorted(set(cp) - set(cc)):
            out.append(Change(
                "column_removed", f"{base}[{cp[cname]['name']}]",
                f"column {tname}.{cp[cname]['name']!r} dropped — consumers "
                f"reading it break", BREAKING))
        for cname in sorted(set(cc) - set(cp)):
            c = cc[cname]
            if c.get("nullable") is False and "default" not in c:
                out.append(Change(
                    "column_added_not_null", f"{base}[{c['name']}]",
                    f"column {tname}.{c['name']!r} added NOT NULL without "
                    f"default — existing writers break", BREAKING))
            else:
                out.append(Change(
                    "column_added", f"{base}[{c['name']}]",
                    f"column {tname}.{c['name']!r} added (additive)",
                    ADDITIVE))
        for cname in sorted(set(cp) & set(cc)):
            op, oc = cp[cname], cc[cname]
            loc = f"{base}[{op['name']}]"
            if op["type"].strip().lower() != oc["type"].strip().lower():
                cls, detail = _compare_db_type(op["type"], oc["type"])
                ct = {"breaking": "column_type_narrowed",
                      "additive": "column_type_widened",
                      "unknown": "column_type_indeterminate"}[cls]
                out.append(Change(
                    ct, loc + ".type",
                    f"column {tname}.{op['name']!r} type {op['type']!r} -> "
                    f"{oc['type']!r}: {detail}", cls))
            if op.get("nullable") is True and oc.get("nullable") is False:
                out.append(Change(
                    "column_nullable_tightened", loc + ".nullable",
                    f"column {tname}.{op['name']!r} no longer nullable — "
                    f"existing writers may break", BREAKING))
            elif op.get("nullable") is False and oc.get("nullable") is True:
                out.append(Change(
                    "column_nullable_widened", loc + ".nullable",
                    f"column {tname}.{op['name']!r} now nullable "
                    f"(widening)", ADDITIVE))
    return out


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def compare_specs(prev_doc: Any, cur_doc: Any, kind: str) -> List[Change]:
    """Dispatch by document format + declared kind. Mismatches are UNKNOWN
    (fail-closed), never guessed."""
    fp, fc = detect_format(prev_doc), detect_format(cur_doc)
    if fp == FORMAT_SWAGGER2 or fc == FORMAT_SWAGGER2:
        return [Change("swagger2_unsupported", "(root)",
                       "Swagger 2.0 specs are not supported; convert to "
                       "OpenAPI 3.x — compatibility indeterminate", UNKNOWN)]
    if fp == FORMAT_UNKNOWN or fc == FORMAT_UNKNOWN:
        return [Change("spec_format_unknown", "(root)",
                       "spec document format not recognized (expected "
                       "OpenAPI 3.x, JSON-Schema or db_schema tables); "
                       "compatibility indeterminate", UNKNOWN)]
    if fp != fc:
        return [Change("spec_format_mismatch", "(root)",
                       f"previous format {fp!r} != current format {fc!r}; "
                       f"compatibility indeterminate", UNKNOWN)]
    if kind == "db_schema":
        if fp != FORMAT_DB_SCHEMA:
            return [Change("kind_format_mismatch", "(root)",
                           f"kind db_schema requires a tables document, "
                           f"got {fp!r}", UNKNOWN)]
        return diff_db_schema(prev_doc, cur_doc)
    if kind == "rest_api":
        if fp != FORMAT_OPENAPI:
            return [Change("kind_format_mismatch", "(root)",
                           f"kind rest_api requires an OpenAPI 3.x "
                           f"document, got {fp!r}", UNKNOWN)]
        return diff_openapi(prev_doc, cur_doc)
    if fp == FORMAT_OPENAPI:
        if kind in ("rpc", "third_party"):
            return diff_openapi(prev_doc, cur_doc)
        return [Change("kind_format_mismatch", "(root)",
                       f"kind {kind!r} with an OpenAPI document is not a "
                       f"supported combination", UNKNOWN)]
    if fp == FORMAT_DB_SCHEMA:
        if kind == "third_party":
            return diff_db_schema(prev_doc, cur_doc)
        return [Change("kind_format_mismatch", "(root)",
                       f"kind {kind!r} requires a tables document only "
                       f"for db_schema", UNKNOWN)]
    # JSON-Schema payloads
    if kind in ("dto", "message_event", "file_format", "rpc", "third_party"):
        return diff_schema(prev_doc, cur_doc, side="neutral",
                           rp=RefResolver(prev_doc), rc=RefResolver(cur_doc))
    return [Change("kind_format_mismatch", "(root)",
                   f"unsupported kind/format combination: {kind}/{fp}",
                   UNKNOWN)]
