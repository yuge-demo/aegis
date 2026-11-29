"""WP-C contract-check tests — real subprocess execution, real artifacts.

Style mirrors test_engine.py / test_mapper_check.py:
  * tempfile fixture projects (no mocks on the execution path),
  * REAL subprocess of scripts/contract-check.py,
  * importlib.util.spec_from_file_location for the hyphenated script,
  * assertions on real exit codes and on-disk artifacts.

Run:  python3 -m unittest tests.test_contract_check -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

AEGIS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_ROOT))

from core.contract import (  # noqa: E402
    ADDITIVE,
    BREAKING,
    RELAXATION,
    UNKNOWN,
    compare_specs,
    load_registry,
    parse_semver,
)
from core.contract.diff import (  # noqa: E402
    diff_db_schema,
    diff_openapi,
    diff_schema,
)
from core.contract.specs import detect_format  # noqa: E402

SCRIPT = AEGIS_ROOT / "scripts" / "contract-check.py"
ARTIFACT_REL = ".aegis/assessments/contract/contract-scan.json"
EXAMPLE_REGISTRY = AEGIS_ROOT / "governance" / "registries" / "contract.yaml"

# Load the hyphenated script as a module (unit-level access if needed).
_spec = importlib.util.spec_from_file_location("contract_check", SCRIPT)
contract_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract_check)

REQUIRED_ARTIFACT_KEYS = {
    "execution_status", "summary", "findings", "consumer_impact",
    "mode", "version", "checker_id", "rule_id",
}
REQUIRED_SUMMARY_KEYS = {"scanned_files", "findings_count", "unknown_count"}
REQUIRED_FINDING_KEYS = {"id", "severity", "category", "message", "location"}
VALID_STATUSES = {"COMPLETED", "COMPLETED_WITH_FINDINGS", "SKIPPED",
                  "BLOCKED", "UNKNOWN"}


# ---------------------------------------------------------------------------
# fixture builders
# ---------------------------------------------------------------------------

def openapi(paths: dict, version: str = "1.0.0") -> dict:
    return {"openapi": "3.0.3",
            "info": {"title": "fixture", "version": version},
            "paths": paths}


def get_op(response_schema: dict | None = None,
           request_schema: dict | None = None,
           parameters: list | None = None) -> dict:
    op: dict = {"responses": {"200": {"description": "ok"}}}
    if response_schema is not None:
        op["responses"]["200"]["content"] = {
            "application/json": {"schema": response_schema}}
    if request_schema is not None:
        op["requestBody"] = {"content": {
            "application/json": {"schema": request_schema}}}
    if parameters is not None:
        op["parameters"] = parameters
    return op


def obj(props: dict, required: tuple = ()) -> dict:
    s: dict = {"type": "object", "properties": props}
    if required:
        s["required"] = list(required)
    return s


def db_spec(tables: list) -> dict:
    return {"tables": tables}


def table(name: str, columns: list) -> dict:
    return {"name": name, "columns": columns}


def col(name: str, type_: str, nullable: bool = True,
        default=None) -> dict:
    c = {"name": name, "type": type_, "nullable": nullable}
    if default is not None:
        c["default"] = default
    return c


def registry_text(contracts: list) -> str:
    return yaml.safe_dump({"version": 1, "contracts": contracts},
                          sort_keys=False, allow_unicode=True)


def contract(cid: str, kind: str, spec, *, producer: str = "api",
             consumers=("web",), version: str = "1.0.0",
             previous_spec=None, previous_version=None,
             compatibility=None, links=None) -> dict:
    c: dict = {"id": cid, "kind": kind, "version": version,
               "producer": producer, "consumers": list(consumers),
               "spec": spec}
    if previous_spec is not None:
        c["previous_spec"] = previous_spec
    if previous_version is not None:
        c["previous_version"] = previous_version
    if compatibility is not None:
        c["compatibility"] = compatibility
    if links is not None:
        c["links"] = links
    return c


def inline(doc) -> dict:
    return {"inline": doc}


class Project:
    """Tempfile fixture project with a minimal valid aegis-project.yaml."""

    def __init__(self, pid: str = "wpc",
                 modules=("api", "web")) -> None:
        self.root = Path(tempfile.mkdtemp(prefix=f"wpc_{pid}_"))
        (self.root / ".aegis").mkdir()
        mod_yaml = "\n".join(
            f"  - module_id: {m}\n"
            f"    module_path: \"modules/{m}\"\n"
            f"    kind: java\n" for m in modules)
        self.config = self.root / ".aegis" / "aegis-project.yaml"
        self.config.write_text(
            "schema_version: 1\n"
            "project:\n"
            f"  project_id: {pid}\n"
            f"  project_name: {pid} fixture\n"
            "  root: \"..\"\n"
            "modules:\n" + mod_yaml, encoding="utf-8")
        self.registry_path = (self.root / ".aegis" / "governance"
                              / "registries" / "contract.yaml")

    def write_registry(self, text: str) -> Path:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        self.registry_path.write_text(text, encoding="utf-8")
        return self.registry_path

    def write_contracts(self, contracts: list) -> Path:
        return self.write_registry(registry_text(contracts))

    def write_spec(self, rel: str, doc) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(doc, str):
            p.write_text(doc, encoding="utf-8")
        else:
            p.write_text(yaml.safe_dump(doc, sort_keys=False),
                         encoding="utf-8")
        return p

    def run(self, *args: str) -> tuple[int, dict, str]:
        """Real subprocess; --json stdout must equal the on-disk artifact."""
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), *args, "--json"],
            capture_output=True, text=True, cwd=str(self.root), timeout=120)
        self.assert_artifact(proc)
        art = json.loads(proc.stdout)
        disk = json.loads((self.root / ARTIFACT_REL).read_text())
        if art != disk:
            raise AssertionError("stdout artifact != on-disk artifact")
        return proc.returncode, art, proc.stderr

    def assert_artifact(self, proc) -> None:
        if proc.returncode not in (0, 2, 3, 4):
            raise AssertionError(
                f"unexpected exit {proc.returncode}: {proc.stderr}")
        art = json.loads(proc.stdout)
        missing = REQUIRED_ARTIFACT_KEYS - set(art)
        if missing:
            raise AssertionError(f"artifact missing keys: {missing}")
        if art["execution_status"] not in VALID_STATUSES:
            raise AssertionError(f"bad status {art['execution_status']}")
        missing = REQUIRED_SUMMARY_KEYS - set(art["summary"])
        if missing:
            raise AssertionError(f"summary missing keys: {missing}")
        for f in art["findings"]:
            missing = REQUIRED_FINDING_KEYS - set(f)
            if missing:
                raise AssertionError(f"finding missing keys: {missing}")

    def scan(self, *extra: str) -> tuple[int, dict, str]:
        return self.run("scan", "--config", str(self.config), *extra)


def findings_of(art: dict, **kw) -> list:
    out = art["findings"]
    for k, v in kw.items():
        out = [f for f in out if f.get(k) == v]
    return out


def change_types(art: dict) -> set:
    return {f.get("change_type") for f in art["findings"]
            if f.get("change_type")}


# ---------------------------------------------------------------------------
# registry lifecycle: absent / malformed / clean
# ---------------------------------------------------------------------------

class RegistryLifecycleTests(unittest.TestCase):

    def test_registry_absent_skipped_exit0(self):
        p = Project()
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "SKIPPED")
        self.assertEqual(art["findings"], [])
        self.assertEqual(art["summary"]["findings_count"], 0)
        self.assertTrue(art["reasons"])
        self.assertTrue((p.root / ARTIFACT_REL).is_file())

    def test_registry_override_absent_skipped(self):
        p = Project()
        rc, art, _ = p.scan("--registry", str(p.root / "nope.yaml"))
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "SKIPPED")

    def test_malformed_yaml_blocked_exit4(self):
        p = Project()
        p.write_registry("contracts: [unclosed\n")
        rc, art, _ = p.scan()
        self.assertEqual(rc, 4)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(findings_of(art, category="registry"))

    def test_top_level_sequence_blocked(self):
        p = Project()
        p.write_registry("- a\n- b\n")
        rc, art, _ = p.scan()
        self.assertEqual(rc, 4)
        self.assertEqual(art["execution_status"], "BLOCKED")

    def test_duplicate_contract_id_blocked(self):
        p = Project()
        c = contract("dup", "dto", inline(obj({"x": {"type": "string"}})))
        p.write_contracts([c, dict(c)])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 4)
        self.assertEqual(art["execution_status"], "BLOCKED")

    def test_unknown_kind_blocked(self):
        p = Project()
        p.write_contracts([contract("k", "grpc_stream",
                                    inline(obj({"x": {"type": "string"}})))])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 4)
        self.assertEqual(art["execution_status"], "BLOCKED")

    def test_missing_version_blocked(self):
        p = Project()
        c = contract("nov", "dto", inline(obj({"x": {"type": "string"}})))
        del c["version"]
        p.write_contracts([c])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 4)

    def test_duplicate_yaml_key_blocked_frozen_prepass(self):
        p = Project()
        # F-26: duplicate mapping key must be rejected by the frozen loader
        # pre-pass reused by the registry loader (EQ-05).
        p.write_registry(
            "version: 1\n"
            "contracts:\n"
            "  - id: dupkey\n"
            "    id: dupkey2\n"
            "    kind: dto\n"
            "    version: \"1.0.0\"\n"
            "    producer: api\n"
            "    consumers: [web]\n"
            "    spec:\n"
            "      inline: {type: object}\n")
        rc, art, _ = p.scan()
        self.assertEqual(rc, 4)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(any("duplicate" in f["message"].lower()
                            for f in art["findings"]))

    def test_spec_path_escape_blocked(self):
        p = Project()
        p.write_contracts([contract("esc", "dto", "../../outside.yaml")])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 4)
        self.assertEqual(art["execution_status"], "BLOCKED")

    def test_empty_contracts_clean(self):
        p = Project()
        p.write_contracts([])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["findings_count"], 0)

    def test_invalid_config_blocked_with_fallback_artifact(self):
        p = Project()
        p.config.write_text("schema_version: 99\n", encoding="utf-8")
        rc, art, _ = p.scan()
        self.assertEqual(rc, 4)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(findings_of(art, category="config"))
        self.assertTrue((p.root / ARTIFACT_REL).is_file())

    def test_registry_override_present_evaluated(self):
        p = Project()
        alt = p.root / "custom-registry.yaml"
        alt.write_text(registry_text(
            [contract("alt", "dto", inline(obj({"x": {"type": "string"}})))]),
            encoding="utf-8")
        rc, art, _ = p.scan("--registry", str(alt))
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["contracts_evaluated"], 1)


# ---------------------------------------------------------------------------
# OpenAPI breaking changes
# ---------------------------------------------------------------------------

class RestApiBreakingTests(unittest.TestCase):

    def _two(self, prev_paths, cur_paths, **kw):
        p = Project()
        p.write_contracts([contract(
            "asset-api", "rest_api", inline(openapi(cur_paths)),
            previous_spec=inline(openapi(prev_paths)), **kw)])
        return p

    def test_operation_removed_blocking(self):
        prev = {"/assets": {"get": get_op(), "post": get_op()}}
        cur = {"/assets": {"get": get_op()}}
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        fs = findings_of(art, change_type="operation_removed")
        self.assertEqual(len(fs), 1)
        self.assertTrue(fs[0]["blocking"])
        self.assertEqual(fs[0]["severity"], "high")
        self.assertIn("web", fs[0]["message"])
        self.assertEqual(fs[0]["consumers"], ["web"])

    def test_path_removed_blocking(self):
        p = self._two({"/assets": {"get": get_op()},
                       "/assets/{id}": {"get": get_op()}},
                      {"/assets": {"get": get_op()}})
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("path_removed", change_types(art))

    def test_required_request_field_removed_blocking(self):
        prev = {"/assets": {"post": get_op(request_schema=obj(
            {"id": {"type": "string"}, "name": {"type": "string"}},
            ("id", "name")))}}
        cur = {"/assets": {"post": get_op(request_schema=obj(
            {"id": {"type": "string"}}, ("id",)))}}
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        fs = findings_of(art, change_type="property_removed", blocking=True)
        self.assertEqual(len(fs), 1)
        self.assertIn("requestBody", fs[0]["location"])

    def test_request_required_added_blocking(self):
        prev = {"/assets": {"post": get_op(request_schema=obj(
            {"id": {"type": "string"}, "code": {"type": "string"}},
            ("id",)))}}
        cur = {"/assets": {"post": get_op(request_schema=obj(
            {"id": {"type": "string"}, "code": {"type": "string"}},
            ("id", "code")))}}
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("required_added", change_types(art))

    def test_response_property_removed_blocking(self):
        prev = {"/assets": {"get": get_op(response_schema=obj(
            {"id": {"type": "string"}, "name": {"type": "string"}},
            ("id", "name")))}}
        cur = {"/assets": {"get": get_op(response_schema=obj(
            {"id": {"type": "string"}}, ("id",)))}}
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("property_removed", change_types(art))
        self.assertIn("required_removed", change_types(art))

    def test_response_status_removed_blocking(self):
        prev_op = get_op()
        prev_op["responses"]["404"] = {"description": "not found"}
        p = self._two({"/a": {"get": prev_op}}, {"/a": {"get": get_op()}})
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("response_status_removed", change_types(art))

    def test_parameter_removed_blocking(self):
        prev = {"/a": {"get": get_op(parameters=[
            {"name": "tenant", "in": "query", "required": True,
             "schema": {"type": "string"}}])}}
        cur = {"/a": {"get": get_op()}}
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("parameter_removed", change_types(art))

    def test_required_parameter_added_blocking(self):
        prev = {"/a": {"get": get_op()}}
        cur = {"/a": {"get": get_op(parameters=[
            {"name": "tenant", "in": "query", "required": True,
             "schema": {"type": "string"}}])}}
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("parameter_added_required", change_types(art))

    def test_additive_changes_pass_exit0(self):
        prev = {"/assets": {"get": get_op(response_schema=obj(
            {"id": {"type": "string"}}, ("id",)))}}
        cur = {"/assets": {"get": get_op(response_schema=obj(
            {"id": {"type": "string"}, "remark": {"type": "string"}},
            ("id",)))},
               "/assets/search": {"get": get_op()}}
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertFalse(any(f["blocking"] for f in art["findings"]))
        self.assertFalse(any(f["unknown"] for f in art["findings"]))
        self.assertTrue(all(f["category"] == "additive_change"
                            for f in art["findings"]))
        self.assertIn("path_added", change_types(art))
        self.assertIn("property_added", change_types(art))

    def test_request_required_relaxation_is_advisory(self):
        prev = {"/a": {"post": get_op(request_schema=obj(
            {"id": {"type": "string"}, "name": {"type": "string"}},
            ("id", "name")))}}
        cur = {"/a": {"post": get_op(request_schema=obj(
            {"id": {"type": "string"}, "name": {"type": "string"}},
            ("id",)))}}
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertIn("required_removed", change_types(art))
        self.assertFalse(any(f["blocking"] for f in art["findings"]))

    def test_identical_specs_clean_completed(self):
        paths = {"/assets": {"get": get_op(response_schema=obj(
            {"id": {"type": "string"}}, ("id",)))}}
        p = self._two(paths, paths)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["findings_count"], 0)

    def test_ref_resolution_breaking_inside_components(self):
        prev = openapi({"/a": {"get": get_op(response_schema={
            "$ref": "#/components/schemas/Asset"})}})
        prev["components"] = {"schemas": {"Asset": obj(
            {"id": {"type": "string"}, "name": {"type": "string"}},
            ("id", "name"))}}
        cur = openapi({"/a": {"get": get_op(response_schema={
            "$ref": "#/components/schemas/Asset"})}})
        cur["components"] = {"schemas": {"Asset": obj(
            {"id": {"type": "string"}}, ("id",))}}
        p = Project()
        p.write_contracts([contract("ref-api", "rest_api", inline(cur),
                                    previous_spec=inline(prev))])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("property_removed", change_types(art))

    def test_chained_ref_breaking_detected(self):
        # Asset -> Base chain; the breaking change lives in Base.
        def doc(base_props, base_req):
            d = openapi({"/a": {"get": get_op(response_schema={
                "$ref": "#/components/schemas/Asset"})}})
            d["components"] = {"schemas": {
                "Asset": {"$ref": "#/components/schemas/Base"},
                "Base": obj(base_props, base_req)}}
            return d
        p = Project()
        p.write_contracts([contract(
            "chain", "rest_api",
            inline(doc({"id": {"type": "string"}}, ("id",))),
            previous_spec=inline(doc(
                {"id": {"type": "string"}, "name": {"type": "string"}},
                ("id", "name"))))])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("property_removed", change_types(art))

    def test_cyclic_ref_unknown(self):
        d = openapi({"/a": {"get": get_op(response_schema={
            "$ref": "#/components/schemas/Loop"})}})
        d["components"] = {"schemas": {
            "Loop": {"$ref": "#/components/schemas/Loop"}}}
        p = Project()
        p.write_contracts([contract("loop", "rest_api", inline(d),
                                    previous_spec=inline(d))])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertIn("ref_unresolved", change_types(art))

    def test_external_ref_unresolved_unknown(self):
        prev = openapi({"/a": {"get": get_op(response_schema={
            "$ref": "#/components/schemas/Asset"})}})
        cur = openapi({"/a": {"get": get_op(response_schema={
            "$ref": "external.json#/Asset"})}})
        p = Project()
        p.write_contracts([contract("ext-ref", "rest_api", inline(cur),
                                    previous_spec=inline(prev))])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertGreaterEqual(art["summary"]["unknown_count"], 1)


# ---------------------------------------------------------------------------
# JSON-Schema contracts: dto / message_event / file_format
# ---------------------------------------------------------------------------

class SchemaContractTests(unittest.TestCase):

    def _two(self, kind, prev, cur, **kw):
        p = Project()
        p.write_contracts([contract("schema-c", kind, inline(cur),
                                    previous_spec=inline(prev), **kw)])
        return p

    def test_dto_property_removed_required_added_type_changed(self):
        prev = obj({"id": {"type": "string"},
                    "name": {"type": "string"},
                    "count": {"type": "integer"}}, ("id",))
        cur = obj({"id": {"type": "integer"},
                   "count": {"type": "integer"}}, ("id", "count"))
        p = self._two("dto", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        types = change_types(art)
        self.assertIn("property_removed", types)
        self.assertIn("required_added", types)
        self.assertIn("type_changed", types)
        self.assertEqual(len(findings_of(art, blocking=True)), 3)

    def test_message_event_enum_value_removed(self):
        prev = obj({"status": {"type": "string",
                               "enum": ["created", "updated", "deleted"]}},
                   ("status",))
        cur = obj({"status": {"type": "string",
                              "enum": ["created", "updated"]}}, ("status",))
        p = self._two("message_event", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("enum_value_removed", change_types(art))

    def test_file_format_additional_properties_narrowed(self):
        prev = {"type": "object", "properties": {"a": {"type": "string"}},
                "additionalProperties": True}
        cur = {"type": "object", "properties": {"a": {"type": "string"}},
               "additionalProperties": False}
        p = self._two("file_format", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("additional_properties_narrowed", change_types(art))

    def test_dto_additive_property_pass(self):
        prev = obj({"id": {"type": "string"}}, ("id",))
        cur = obj({"id": {"type": "string"},
                   "remark": {"type": "string"}}, ("id",))
        p = self._two("dto", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertIn("property_added", change_types(art))

    def test_nested_pointer_location(self):
        prev = obj({"inner": obj({"x": {"type": "string"},
                                    "y": {"type": "string"}})})
        cur = obj({"inner": obj({"x": {"type": "string"}})})
        p = self._two("dto", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        fs = findings_of(art, change_type="property_removed")
        self.assertTrue(any("properties[inner]" in f["location"]
                            for f in fs))

    def test_enum_value_added_additive(self):
        prev = obj({"s": {"enum": ["a"]}})
        cur = obj({"s": {"enum": ["a", "b"]}})
        p = self._two("dto", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertIn("enum_value_added", change_types(art))

    def test_composition_change_unknown(self):
        prev = obj({"v": {"anyOf": [{"type": "string"},
                                     {"type": "integer"}]}})
        cur = obj({"v": {"anyOf": [{"type": "string"}]}})
        p = self._two("dto", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertGreaterEqual(art["summary"]["unknown_count"], 1)

    def test_pattern_change_unknown(self):
        prev = obj({"code": {"type": "string", "pattern": "^[a-z]+$"}})
        cur = obj({"code": {"type": "string", "pattern": "^[a-z0-9]+$"}})
        p = self._two("dto", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")

    def test_maxlength_narrowing_blocking(self):
        prev = obj({"name": {"type": "string", "maxLength": 200}})
        cur = obj({"name": {"type": "string", "maxLength": 50}})
        p = self._two("dto", prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)


# ---------------------------------------------------------------------------
# db_schema migration risk
# ---------------------------------------------------------------------------

class DbSchemaTests(unittest.TestCase):

    def _two(self, prev, cur, **kw):
        p = Project()
        p.write_contracts([contract("db-c", "db_schema", inline(cur),
                                    previous_spec=inline(prev), **kw)])
        return p

    def test_table_removed_blocking(self):
        prev = db_spec([table("asset_card", [col("id", "bigint", False)]),
                        table("asset_log", [col("id", "bigint", False)])])
        cur = db_spec([table("asset_card", [col("id", "bigint", False)])])
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("table_removed", change_types(art))

    def test_column_removed_blocking(self):
        prev = db_spec([table("asset_card", [
            col("id", "bigint", False), col("remark", "varchar(500)")])])
        cur = db_spec([table("asset_card", [col("id", "bigint", False)])])
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("column_removed", change_types(art))

    def test_type_narrowing_blocking(self):
        prev = db_spec([table("t", [
            col("name", "varchar(200)"), col("amount", "bigint")])])
        cur = db_spec([table("t", [
            col("name", "varchar(50)"), col("amount", "int")])])
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        fs = findings_of(art, change_type="column_type_narrowed")
        self.assertEqual(len(fs), 2)

    def test_not_null_column_added_without_default_blocking(self):
        prev = db_spec([table("t", [col("id", "bigint", False)])])
        cur = db_spec([table("t", [col("id", "bigint", False),
                                   col("owner", "varchar(64)", False)])])
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("column_added_not_null", change_types(art))

    def test_nullable_tightened_blocking(self):
        prev = db_spec([table("t", [col("remark", "varchar(500)", True)])])
        cur = db_spec([table("t", [col("remark", "varchar(500)", False)])])
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("column_nullable_tightened", change_types(art))

    def test_additive_column_and_widening_pass(self):
        prev = db_spec([table("t", [
            col("id", "bigint", False), col("name", "varchar(100)")])])
        cur = db_spec([table("t", [
            col("id", "bigint", False), col("name", "varchar(200)"),
            col("remark", "varchar(500)", True)])])
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertFalse(any(f["blocking"] for f in art["findings"]))
        self.assertIn("column_added", change_types(art))

    def test_not_null_column_added_with_default_additive(self):
        prev = db_spec([table("t", [col("id", "bigint", False)])])
        cur = db_spec([table("t", [col("id", "bigint", False),
                                   col("status", "varchar(20)", False,
                                       default="active")])])
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)

    def test_unknown_type_change_indeterminate(self):
        prev = db_spec([table("t", [col("x", "some_custom_type")])])
        cur = db_spec([table("t", [col("x", "other_custom_type")])])
        p = self._two(prev, cur)
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertGreaterEqual(art["summary"]["unknown_count"], 1)


# ---------------------------------------------------------------------------
# consumer impact
# ---------------------------------------------------------------------------

class ConsumerImpactTests(unittest.TestCase):

    def test_impact_lists_consumers_per_breaking_change(self):
        p = Project(modules=("api", "web", "inventory"))
        prev = obj({"id": {"type": "string"}, "name": {"type": "string"}})
        cur = obj({"id": {"type": "string"}})
        p.write_contracts([
            contract("dto-a", "dto", inline(cur), previous_spec=inline(prev),
                     consumers=("web", "inventory", "external-system")),
            contract("dto-b", "dto", inline(cur), previous_spec=inline(prev),
                     producer="web", consumers=("api",)),
        ])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        impact = {i["contract_id"]: i for i in art["consumer_impact"]}
        self.assertEqual(set(impact), {"dto-a", "dto-b"})
        a = impact["dto-a"]
        self.assertEqual(a["consumers"],
                         ["web", "inventory", "external-system"])
        self.assertEqual(a["internal_consumers"], ["web", "inventory"])
        self.assertEqual(a["external_consumers"], ["external-system"])
        self.assertEqual(len(a["breaking_change_ids"]), 1)
        # ids must resolve to real blocking findings of that contract
        by_id = {f["id"]: f for f in art["findings"]}
        for fid in a["breaking_change_ids"]:
            self.assertTrue(by_id[fid]["blocking"])
            self.assertEqual(by_id[fid]["contract_id"], "dto-a")
        self.assertEqual(impact["dto-b"]["consumers"], ["api"])

    def test_breaking_without_consumers_still_blocking(self):
        p = Project()
        prev = obj({"id": {"type": "string"}, "name": {"type": "string"}})
        cur = obj({"id": {"type": "string"}})
        p.write_contracts([contract("solo", "dto", inline(cur),
                                    previous_spec=inline(prev), consumers=())])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertIn("no declared consumers",
                      art["findings"][0]["message"])
        self.assertEqual(art["consumer_impact"][0]["consumers"], [])

    def test_additive_change_impact_recorded(self):
        p = Project()
        prev = obj({"id": {"type": "string"}})
        cur = obj({"id": {"type": "string"}, "x": {"type": "string"}})
        p.write_contracts([contract("add", "dto", inline(cur),
                                    previous_spec=inline(prev))])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        imp = art["consumer_impact"][0]
        self.assertEqual(imp["breaking_change_ids"], [])
        self.assertEqual(len(imp["additive_change_ids"]), 1)


# ---------------------------------------------------------------------------
# version / compatibility metadata + traceability links
# ---------------------------------------------------------------------------

class MetadataAndLinksTests(unittest.TestCase):

    def _breaking_dto(self, p, version, previous_version, strategy="semver"):
        prev = obj({"id": {"type": "string"}, "name": {"type": "string"}})
        cur = obj({"id": {"type": "string"}})
        p.write_contracts([contract(
            "ver", "dto", inline(cur), previous_spec=inline(prev),
            version=version, previous_version=previous_version,
            compatibility={"strategy": strategy})])

    def test_breaking_without_major_bump_blocking(self):
        p = Project()
        self._breaking_dto(p, "1.1.0", "1.0.0")
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        fs = findings_of(art, category="compatibility", blocking=True)
        self.assertEqual(len(fs), 1)
        self.assertIn("major bump", fs[0]["message"])

    def test_breaking_with_major_bump_no_compat_finding(self):
        p = Project()
        self._breaking_dto(p, "2.0.0", "1.0.0")
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)  # breaking change itself still blocks
        self.assertEqual(findings_of(art, category="compatibility"), [])

    def test_zero_x_series_minor_bump_accepted(self):
        p = Project()
        self._breaking_dto(p, "0.2.0", "0.1.0")
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertEqual(findings_of(art, category="compatibility"), [])

    def test_zero_x_series_patch_only_blocking(self):
        p = Project()
        self._breaking_dto(p, "0.1.1", "0.1.0")
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertTrue(findings_of(art, category="compatibility",
                                    blocking=True))

    def test_breaking_without_previous_version_advisory(self):
        p = Project()
        prev = obj({"id": {"type": "string"}, "name": {"type": "string"}})
        cur = obj({"id": {"type": "string"}})
        p.write_contracts([contract(
            "nover", "dto", inline(cur), previous_spec=inline(prev),
            compatibility={"strategy": "semver"})])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        fs = findings_of(art, category="compatibility")
        self.assertEqual(len(fs), 1)
        self.assertFalse(fs[0]["blocking"])

    def test_version_not_semver_advisory(self):
        p = Project()
        p.write_contracts([contract(
            "badver", "dto", inline(obj({"x": {"type": "string"}})),
            version="v1", compatibility={"strategy": "semver"})])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        fs = findings_of(art, category="compatibility")
        self.assertEqual(len(fs), 1)
        self.assertFalse(fs[0]["blocking"])

    def test_deprecated_advisory(self):
        p = Project()
        p.write_contracts([contract(
            "dep", "dto", inline(obj({"x": {"type": "string"}})),
            compatibility={"strategy": "semver", "deprecated": True,
                           "sunset": "2027-01-01"})])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        fs = findings_of(art, category="deprecation")
        self.assertEqual(len(fs), 1)
        self.assertIn("2027-01-01", fs[0]["message"])

    def test_missing_test_link_advisory(self):
        p = Project()
        p.write_contracts([contract(
            "lnk", "dto", inline(obj({"x": {"type": "string"}})),
            links={"tests": ["tests/missing_contract_test.java"]})])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        fs = findings_of(art, category="traceability")
        self.assertEqual(len(fs), 1)
        self.assertFalse(fs[0]["blocking"])

    def test_existing_test_link_clean(self):
        p = Project()
        p.write_spec("tests/asset_contract_test.java", "// test\n")
        p.write_contracts([contract(
            "lnk", "dto", inline(obj({"x": {"type": "string"}})),
            links={"tests": ["tests/asset_contract_test.java"]})])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED")

    def test_adr_link_missing_and_invalid(self):
        p = Project()
        p.write_contracts([contract(
            "adr", "dto", inline(obj({"x": {"type": "string"}})),
            links={"adrs": ["ADR-9999", "ADR-6"]})])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        fs = findings_of(art, category="traceability")
        self.assertEqual(len(fs), 2)

    def test_adr_link_present_clean(self):
        p = Project()
        adr_dir = p.root / ".aegis" / "governance" / "adr"
        adr_dir.mkdir(parents=True)
        (adr_dir / "ADR-0006-contract-governance.md").write_text("# ADR\n")
        p.write_contracts([contract(
            "adr", "dto", inline(obj({"x": {"type": "string"}})),
            links={"adrs": ["ADR-0006"]})])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED")

    def test_producer_undeclared_blocking(self):
        p = Project()
        p.write_contracts([contract(
            "ghost", "dto", inline(obj({"x": {"type": "string"}})),
            producer="ghost-module")])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        fs = findings_of(art, category="registry")
        self.assertEqual(len(fs), 1)
        self.assertTrue(fs[0]["blocking"])

    def test_third_party_external_producer_allowed(self):
        p = Project()
        p.write_contracts([contract(
            "vendor", "third_party",
            inline(obj({"x": {"type": "string"}})),
            producer="external-vendor")])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED")


# ---------------------------------------------------------------------------
# fail-closed behavior
# ---------------------------------------------------------------------------

class FailClosedTests(unittest.TestCase):

    def test_missing_spec_file_unknown_exit3(self):
        p = Project()
        p.write_contracts([contract("miss", "dto", "specs/missing.yaml")])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertEqual(art["summary"]["unknown_count"], 1)
        self.assertEqual(len(art["findings"]), 1)  # never dropped

    def test_unparseable_spec_file_unknown(self):
        p = Project()
        p.write_spec("specs/bad.yaml", "a: [unclosed\n")
        p.write_contracts([contract("bad", "dto", "specs/bad.yaml")])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")

    def test_swagger2_unsupported_unknown(self):
        p = Project()
        prev = {"swagger": "2.0", "info": {"title": "t", "version": "1"},
                "paths": {}}
        cur = {"swagger": "2.0", "info": {"title": "t", "version": "1"},
               "paths": {"/new": {}}}
        p.write_contracts([contract("sw", "rest_api", inline(cur),
                                    previous_spec=inline(prev))])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertIn("swagger2_unsupported", change_types(art))

    def test_kind_format_mismatch_unknown(self):
        p = Project()
        p.write_contracts([contract(
            "mism", "rest_api", inline(obj({"x": {"type": "string"}})))])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")
        self.assertIn("kind_format_mismatch", change_types(art))

    def test_blocking_dominates_unknown(self):
        p = Project()
        prev = obj({"id": {"type": "string"}, "name": {"type": "string"}})
        cur = obj({"id": {"type": "string"}})
        p.write_contracts([
            contract("brk", "dto", inline(cur), previous_spec=inline(prev)),
            contract("unk", "dto", "specs/missing.yaml"),
        ])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertEqual(art["summary"]["unknown_count"], 1)
        self.assertTrue(findings_of(art, unknown=True))
        self.assertTrue(findings_of(art, blocking=True))

    def test_file_specs_counted_in_scanned_files(self):
        p = Project()
        prev = obj({"id": {"type": "string"}, "name": {"type": "string"}})
        cur = obj({"id": {"type": "string"}})
        p.write_spec("specs/prev.yaml", prev)
        p.write_spec("specs/cur.yaml", cur)
        p.write_contracts([contract(
            "files", "dto", "specs/cur.yaml",
            previous_spec="specs/prev.yaml")])
        rc, art, _ = p.scan()
        self.assertEqual(rc, 2)
        self.assertEqual(art["summary"]["scanned_files"], 2)


# ---------------------------------------------------------------------------
# compare mode (--previous / --current)
# ---------------------------------------------------------------------------

class CompareModeTests(unittest.TestCase):

    def test_compare_breaking_exit2(self):
        p = Project()
        prev = p.write_spec("prev.yaml", openapi(
            {"/a": {"get": get_op(), "post": get_op()}}))
        cur = p.write_spec("cur.yaml", openapi({"/a": {"get": get_op()}}))
        rc, art, _ = p.run("compare", "--previous", str(prev),
                           "--current", str(cur))
        self.assertEqual(rc, 2)
        self.assertEqual(art["mode"], "compare")
        self.assertIn("operation_removed", change_types(art))
        self.assertEqual(art["summary"]["scanned_files"], 2)

    def test_compare_additive_exit0(self):
        p = Project()
        prev = p.write_spec("prev.yaml", obj({"id": {"type": "string"}}))
        cur = p.write_spec("cur.yaml", obj(
            {"id": {"type": "string"}, "x": {"type": "string"}}))
        rc, art, _ = p.run("compare", "--previous", str(prev),
                           "--current", str(cur))
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED_WITH_FINDINGS")
        self.assertIn("property_added", change_types(art))

    def test_compare_identical_clean(self):
        p = Project()
        doc = obj({"id": {"type": "string"}}, ("id",))
        prev = p.write_spec("prev.yaml", doc)
        cur = p.write_spec("cur.yaml", doc)
        rc, art, _ = p.run("compare", "--previous", str(prev),
                           "--current", str(cur))
        self.assertEqual(rc, 0)
        self.assertEqual(art["execution_status"], "COMPLETED")

    def test_compare_db_kind_inferred(self):
        p = Project()
        prev = p.write_spec("prev.yaml", db_spec(
            [table("t", [col("id", "bigint", False),
                         col("x", "varchar(10)")])]))
        cur = p.write_spec("cur.yaml", db_spec(
            [table("t", [col("id", "bigint", False)])]))
        rc, art, _ = p.run("compare", "--previous", str(prev),
                           "--current", str(cur))
        self.assertEqual(rc, 2)
        self.assertIn("column_removed", change_types(art))

    def test_compare_explicit_kind_and_consumers(self):
        p = Project()
        prev = p.write_spec("prev.yaml", obj(
            {"id": {"type": "string"}, "name": {"type": "string"}}))
        cur = p.write_spec("cur.yaml", obj({"id": {"type": "string"}}))
        rc, art, _ = p.run("compare", "--previous", str(prev),
                           "--current", str(cur), "--kind", "dto",
                           "--consumers", "web,inventory")
        self.assertEqual(rc, 2)
        f = findings_of(art, blocking=True)[0]
        self.assertEqual(f["consumers"], ["web", "inventory"])
        self.assertIn("web, inventory", f["message"])
        self.assertEqual(art["consumer_impact"][0]["consumers"],
                         ["web", "inventory"])

    def test_compare_missing_file_blocked(self):
        p = Project()
        cur = p.write_spec("cur.yaml", obj({"id": {"type": "string"}}))
        rc, art, _ = p.run("compare", "--previous",
                           str(p.root / "nope.yaml"), "--current", str(cur))
        self.assertEqual(rc, 4)
        self.assertEqual(art["execution_status"], "BLOCKED")
        self.assertTrue(findings_of(art, category="spec_input"))

    def test_compare_with_config_artifact_root(self):
        p = Project()
        other = Path(tempfile.mkdtemp(prefix="wpc_elsewhere_"))
        prev = p.write_spec("prev.yaml", obj({"id": {"type": "string"}}))
        cur = p.write_spec("cur.yaml", obj(
            {"id": {"type": "string"}, "x": {"type": "string"}}))
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "compare",
             "--previous", str(prev), "--current", str(cur),
             "--config", str(p.config), "--json"],
            capture_output=True, text=True, cwd=str(other), timeout=120)
        self.assertEqual(proc.returncode, 0)
        art = json.loads(proc.stdout)
        self.assertEqual(art["config"]["project_id"], "wpc")
        self.assertTrue((p.root / ARTIFACT_REL).is_file())
        self.assertFalse((other / ARTIFACT_REL).exists())

    def test_compare_unknown_format_unknown(self):
        p = Project()
        prev = p.write_spec("prev.yaml", {"random": "document"})
        cur = p.write_spec("cur.yaml", {"random": "document2"})
        rc, art, _ = p.run("compare", "--previous", str(prev),
                           "--current", str(cur))
        self.assertEqual(rc, 3)
        self.assertEqual(art["execution_status"], "UNKNOWN")


# ---------------------------------------------------------------------------
# shipped example registry
# ---------------------------------------------------------------------------

class ExampleRegistryTests(unittest.TestCase):

    def test_example_registry_valid_and_clean(self):
        p = Project(pid="example",
                    modules=("asset-service", "inventory-service",
                             "web-frontend"))
        adr_dir = p.root / ".aegis" / "governance" / "adr"
        adr_dir.mkdir(parents=True)
        (adr_dir / "ADR-0006-contract-governance.md").write_text("# ADR\n")
        rc, art, _ = p.scan("--registry", str(EXAMPLE_REGISTRY))
        self.assertEqual(rc, 0, art["findings"])
        self.assertEqual(art["execution_status"], "COMPLETED")
        self.assertEqual(art["summary"]["contracts_evaluated"], 3)
        self.assertEqual(art["summary"]["findings_count"], 0)

    def test_example_registry_loads_via_loader(self):
        res = load_registry(EXAMPLE_REGISTRY, EXAMPLE_REGISTRY.parent)
        self.assertTrue(res.ok, [i.message for i in res.issues])
        self.assertEqual(len(res.entries), 3)
        self.assertEqual({e.id for e in res.entries},
                         {"asset-query-api", "asset-created-event",
                          "asset-card-table"})


# ---------------------------------------------------------------------------
# unit-level production function checks (no mocks)
# ---------------------------------------------------------------------------

class DiffUnitTests(unittest.TestCase):

    def test_parse_semver(self):
        self.assertEqual(parse_semver("1.2.3"), (1, 2, 3))
        self.assertEqual(parse_semver("0.0.1"), (0, 0, 1))
        self.assertIsNone(parse_semver("v1.2"))
        self.assertIsNone(parse_semver("1.2"))
        self.assertIsNone(parse_semver(""))
        self.assertIsNone(parse_semver(None))

    def test_identical_subtrees_short_circuit(self):
        doc = obj({"v": {"anyOf": [{"type": "string"},
                                    {"type": "integer"}]}})
        self.assertEqual(diff_schema(doc, doc), [])

    def test_type_widening_additive(self):
        changes = diff_schema({"type": "string"},
                              {"type": ["string", "null"]})
        self.assertTrue(changes)
        self.assertTrue(all(c.classification in (ADDITIVE, RELAXATION)
                            for c in changes))

    def test_db_decimal_precision_narrowing(self):
        prev = db_spec([table("t", [col("amt", "decimal(18,4)")])])
        cur = db_spec([table("t", [col("amt", "decimal(10,2)")])])
        changes = diff_db_schema(prev, cur)
        self.assertTrue(any(c.classification == BREAKING for c in changes))

    def test_openapi_paths_missing_unknown(self):
        changes = diff_openapi({"openapi": "3.0.0"}, {"openapi": "3.0.0"})
        self.assertTrue(any(c.classification == UNKNOWN for c in changes))

    def test_detect_format(self):
        self.assertEqual(detect_format(openapi({})), "openapi")
        self.assertEqual(detect_format({"swagger": "2.0"}), "swagger2")
        self.assertEqual(detect_format(obj({})), "json_schema")
        self.assertEqual(detect_format(db_spec([])), "db_schema")
        self.assertEqual(detect_format({"foo": 1}), "unknown")

    def test_registry_structural_issues_direct(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg = root / "contract.yaml"
            reg.write_text(registry_text([
                contract("a", "dto", inline(obj({}))),
                contract("a", "dto", inline(obj({}))),
            ]))
            res = load_registry(reg, root)
            self.assertFalse(res.ok)
            self.assertTrue(any("duplicate" in i.message.lower()
                                for i in res.issues))


if __name__ == "__main__":
    unittest.main()
