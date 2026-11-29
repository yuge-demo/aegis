#!/usr/bin/env python3
"""AEGIS v1.1 R4 — unified safe governance-registry parsing tests.

Proves every governance registry parses through the SINGLE core-loader safe
authority (EQ-05): UTF-8/BOM, syntax, duplicate-key, recursive-alias, structure,
unknown-field, type, version and file-read errors all fail closed (BLOCKED),
never an empty config that could PASS. Covers architecture (role registry +
role policy), business, contract (registry + spec files), quality, debt,
security, exceptions, risk-tiering and advisory registries.

Per-registry normal/version/unknown-field/type cases are covered by each
domain's own suite (still green); this suite adds the unified safety dimension
(duplicate key / recursive alias / bad YAML / missing file) for ALL registries.
"""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AEGIS = HERE.parent
sys.path.insert(0, str(AEGIS))

from core.loader import (  # noqa: E402
    safe_load_yaml, load_yaml_file, RegistryParseError,
)
from core.business.registry import parse_registry as business_parse  # noqa: E402
from core.contract.registry import load_registry as contract_load  # noqa: E402
from core.contract.specs import read_spec_file  # noqa: E402
from core.quality.registry import load_registry as quality_load  # noqa: E402
from core.security.registry import load_registry as security_load  # noqa: E402
from core.security.advisories import load_advisories  # noqa: E402
from core.architecture.roles import (  # noqa: E402
    load_role_registry, load_role_policy,
)
from core.debt.registry import load_debt_registry  # noqa: E402
from core.engine.risk import load_risk_policy  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "r4_exception_check", AEGIS / "scripts" / "exception-check.py")
EXC = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(EXC)

DUP = "schema_version: 1\ninvariants: []\ninvariants: []\n"
ALIAS = "a: &x\n  b: *x\n"
BAD = "invariants: [\n"


def _safe(fn):
    try:
        return bool(fn())
    except Exception:
        return False


def _business(p):
    return _safe(lambda: not business_parse(p.read_text(encoding="utf-8")).errors)


def _contract(p):
    return _safe(lambda: contract_load(p, p.parent).ok)


def _specs(p):
    return _safe(lambda: read_spec_file(p)[1] is None)


def _quality(p):
    return _safe(lambda: not quality_load(p, p.parent)[1])


def _security(p):
    return _safe(lambda: security_load(p))


def _advisory(p):
    return _safe(lambda: load_advisories([p]))


def _arch_role(p):
    return _safe(lambda: load_role_registry(p))


def _arch_policy(p):
    return _safe(lambda: load_role_policy(p))


def _debt(p):
    return _safe(lambda: load_debt_registry(p)["ok"])


def _exceptions(p):
    return _safe(lambda: EXC.read_registry(p)[1] is None)


def _risk(p):
    return _safe(lambda: load_risk_policy(p))


REGISTRIES = {
    "architecture_roles": _arch_role,
    "architecture_role_policy": _arch_policy,
    "business": _business,
    "contract_registry": _contract,
    "contract_spec": _specs,
    "quality": _quality,
    "debt": _debt,
    "security": _security,
    "exceptions": _exceptions,
    "risk_tiering": _risk,
    "advisory": _advisory,
}


class TestUnifiedSafeEntry(unittest.TestCase):
    def test_normal_mapping_and_list(self):
        self.assertEqual(safe_load_yaml("a: 1\nb: 2\n"), {"a": 1, "b": 2})
        self.assertEqual(safe_load_yaml("- 1\n- 2\n"), [1, 2])

    def test_duplicate_key_rejected(self):
        with self.assertRaises(RegistryParseError) as cm:
            safe_load_yaml(DUP)
        self.assertEqual(cm.exception.code, "DUPLICATE_YAML_KEY")

    def test_recursive_alias_rejected(self):
        with self.assertRaises(RegistryParseError) as cm:
            safe_load_yaml(ALIAS)
        self.assertEqual(cm.exception.code, "RECURSIVE_YAML_ALIAS")

    def test_bad_yaml_rejected(self):
        with self.assertRaises(RegistryParseError) as cm:
            safe_load_yaml(BAD)
        self.assertEqual(cm.exception.code, "YAML_PARSE_ERROR")

    def test_unsafe_tag_rejected(self):
        with self.assertRaises(RegistryParseError):
            safe_load_yaml("x: !!python/object/apply:os.system ['echo hi']\n")


class TestUnifiedFileEntry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r4file-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_bom_tolerated(self):
        p = self.root / "bom.yaml"
        p.write_bytes(b"\xef\xbb\xbf" + "a: 1\n".encode("utf-8"))
        self.assertEqual(load_yaml_file(p), {"a": 1})

    def test_missing_file(self):
        with self.assertRaises(RegistryParseError) as cm:
            load_yaml_file(self.root / "nope.yaml")
        self.assertEqual(cm.exception.code, "FILE_NOT_FOUND")

    def test_encoding_error(self):
        p = self.root / "bad.yaml"
        p.write_bytes(b"\xff\xfe\x00invalid")
        with self.assertRaises(RegistryParseError) as cm:
            load_yaml_file(p)
        self.assertEqual(cm.exception.code, "ENCODING_ERROR")

    def test_never_empty_on_error(self):
        p = self.root / "dup.yaml"
        p.write_text(DUP, encoding="utf-8")
        with self.assertRaises(RegistryParseError):
            load_yaml_file(p)  # raises, never returns {} on error


class TestAllRegistriesFailClosed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hermes-verify-r4reg-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, text):
        p = self.root / "registry.yaml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_duplicate_key_fail_closed(self):
        for name, adapter in REGISTRIES.items():
            with self.subTest(registry=name):
                self.assertFalse(adapter(self._write(DUP)),
                                 f"{name} accepted a duplicate-key registry")

    def test_recursive_alias_fail_closed(self):
        for name, adapter in REGISTRIES.items():
            with self.subTest(registry=name):
                self.assertFalse(adapter(self._write(ALIAS)),
                                 f"{name} accepted a recursive-alias registry")

    def test_bad_yaml_fail_closed(self):
        for name, adapter in REGISTRIES.items():
            with self.subTest(registry=name):
                self.assertFalse(adapter(self._write(BAD)),
                                 f"{name} accepted malformed YAML")

    def test_missing_file_fail_closed(self):
        missing = self.root / "does-not-exist.yaml"
        for name, adapter in REGISTRIES.items():
            with self.subTest(registry=name):
                self.assertFalse(adapter(missing),
                                 f"{name} did not fail closed on a missing file")


if __name__ == "__main__":
    unittest.main()
