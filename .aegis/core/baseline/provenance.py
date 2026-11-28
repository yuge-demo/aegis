"""AD-10 / AD-09 — deterministic local provenance digests (AEGIS P2-E.2.2).

P2-F (orchestrated, verified ScanManifest digests) is not yet implemented, so the
CLI computes ``config_digest`` / ``ruleset_digest`` locally and deterministically
from the VALIDATED ProjectConfig and the enabled rule-definition files. When P2-F
lands, a verified ScanManifest digest takes precedence (the CLI prefers it when
present); these helpers are the fallback, never a fabrication of scan context.

AD-10 guarantees:
  * no cwd guessing — the project root comes from the validated config;
  * no machine absolute paths — every path is expressed project-relative (POSIX);
  * no timestamps, no temporary files;
  * a substantive config / rule change => the digest changes;
  * identical config / rules => an identical digest (canonical NFC + sorted keys,
    reusing core.finding.identity.canonical_json — the SAME normalization base as
    io.compute_content_digest, so there is a single canonicalization owner, EQ-05).

AD-09: a NEW formal baseline must carry complete, well-formed provenance digests
(``seal_new_baseline``). Legacy baselines are never auto-computed or modified; the
both-absent Legacy Compatibility Path lives in lifecycle._resolved_guard.

This module does NOT modify the four checkers, afid1, the project schema, the
loader/validator/models or gate-check (task §6/§12).
"""
from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Optional

from core.finding.identity import canonical_json
from core.models import ProjectConfig, thaw

from .io import finalize_snapshot
from .model import BaselineSnapshot

# Real NEW-baseline digests are SHA-256 (64 lowercase hex); artifact digests carry
# the established ``aart1:`` prefix. (The lifecycle continuity guard uses a looser
# non-empty-string format check so legacy placeholder digests remain comparable.)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_ARTIFACT_DIGEST_RE = re.compile(r"^aart1:[0-9a-f]{64}$")

# Layer-1 rule-definition files that are always active for every project.
_RULESET_ALWAYS = (
    "governance/registry.yaml",
    "governance/lifecycle-model.md",
    "governance/maturity-model.md",
)


def _sha256(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _rel(root: Path, path: Any) -> Optional[str]:
    """Project-relative POSIX path; never a machine absolute path (AD-10)."""
    if not path:
        return None
    try:
        rel = os.path.relpath(str(path), str(root))
    except ValueError:           # different drive on Windows — keep lexical, still no abs leak
        rel = str(path)
    return rel.replace(os.sep, "/")


def config_digest_payload(cfg: ProjectConfig) -> dict:
    """The governance-affecting fields of a VALIDATED config, paths project-relative.

    Included: schema_version, project_id, technology, modules (identity, kind,
    relative roots, package_prefix, owned_tables, allowed_dependencies,
    public_services) and governance (mode, applicable_profiles, checker_settings,
    relative baseline/exceptions paths).

    Excluded: project_name (cosmetic), project_root / config_file (machine paths)
    and build commands (do not affect governance findings). Lists that are sets in
    spirit are sorted so ordering never changes the digest.
    """
    root = Path(cfg.project_root)
    modules = []
    for m in sorted(cfg.modules, key=lambda x: x.module_id):
        modules.append({
            "module_id": m.module_id,
            "module_path": _rel(root, m.module_path),
            "kind": m.kind,
            "source_roots": sorted(p for p in (_rel(root, r) for r in m.source_roots) if p),
            "test_roots": sorted(p for p in (_rel(root, r) for r in m.test_roots) if p),
            "mapper_roots": sorted(p for p in (_rel(root, r) for r in m.mapper_roots) if p),
            "package_prefix": m.package_prefix,
            "owned_tables": sorted(m.owned_tables),
            "allowed_dependencies": sorted(m.allowed_dependencies),
            "public_services": sorted(m.public_services),
        })
    gov = cfg.governance
    return {
        "schema_version": cfg.schema_version,
        "project_id": cfg.project_id,
        "technology": thaw(cfg.technology),
        "modules": modules,
        "governance": {
            "mode": gov.mode,
            "applicable_profiles": sorted(gov.applicable_profiles),
            "checker_settings": thaw(gov.checker_settings),
            "baseline_path": _rel(root, gov.baseline_path),
            "exceptions_path": _rel(root, gov.exceptions_path),
        },
    }


def compute_config_digest(cfg: ProjectConfig) -> str:
    """AD-10 config_digest: SHA-256 over the canonical governance-affecting config.

    ``cfg`` MUST already be loaded and validated by core.loader (the CLI passes the
    validated ProjectConfig). Deterministic for identical governance behaviour.
    """
    return _sha256(config_digest_payload(cfg))


def ruleset_files(applicable_profiles: Any, aegis_dir: Any) -> tuple:
    """Sorted project-relative paths of the enabled rule-definition files.

    Always-active Layer-1 set (registry / lifecycle / maturity / standards/*.md /
    policies/*.yaml) plus the profile.yaml of each applicable technology profile.
    Paths are relative to the AEGIS governance root — never machine absolute.
    """
    aegis_dir = Path(aegis_dir)
    rels: set = set(_RULESET_ALWAYS)
    for sub, pat in (("standards", "*.md"), ("policies", "*.yaml")):
        d = aegis_dir / sub
        if d.is_dir():
            for f in d.glob(pat):
                if f.is_file():
                    rels.add(f.relative_to(aegis_dir).as_posix())
    for p in sorted(set(applicable_profiles or ())):
        rels.add(f"governance/profiles/{p}/profile.yaml")
    return tuple(sorted(rels))


def compute_ruleset_digest(applicable_profiles: Any, *, aegis_dir: Any) -> str:
    """AD-10 ruleset_digest: SHA-256 over the enabled rule-definition files.

    Files are sorted by project-relative path; each content is NFC-normalized. A
    substantive rule content change, or a change to the applicable profile set,
    changes the digest. Identical rules => identical digest. Missing referenced
    files are simply absent from the payload (a substantive difference), so the
    result stays deterministic without timestamps or temp files.
    """
    aegis_dir = Path(aegis_dir)
    payload = []
    for rel in ruleset_files(applicable_profiles, aegis_dir):
        fp = aegis_dir / rel
        if fp.is_file():
            text = unicodedata.normalize("NFC", fp.read_text(encoding="utf-8-sig"))
            payload.append([rel, text])
    return _sha256(payload)


def seal_new_baseline(snapshot: BaselineSnapshot, *, config_digest: Optional[str],
                      ruleset_digest: Optional[str], artifact_digests: Any) -> tuple:
    """AD-09: a NEW formal baseline MUST carry complete, well-formed digests.

    Returns ``(sealed_snapshot, issues)``. ``issues`` non-empty => creation is
    REJECTED (``sealed_snapshot`` is None). This NEVER auto-computes a missing
    digest and NEVER mutates an existing/legacy baseline — it only validates and
    seals a freshly proposed snapshot. P2-E.3's approved write path consumes this.

    Required: a 64-hex config_digest, a 64-hex ruleset_digest, and for EVERY checker
    in the complete scan provenance (``checker_execution_status`` / ``checker_versions``,
    including zero-finding checkers) a valid checker_version, an execution_status and
    an ``aart1:`` artifact digest. Checkers outside the provenance are NOT required.
    """
    issues = []
    if not isinstance(config_digest, str) or not _HEX64_RE.fullmatch(config_digest):
        issues.append("NEW_BASELINE_CONFIG_DIGEST_REQUIRED")
    if not isinstance(ruleset_digest, str) or not _HEX64_RE.fullmatch(ruleset_digest):
        issues.append("NEW_BASELINE_RULESET_DIGEST_REQUIRED")
    # BL-09: required checkers come from the COMPLETE scan provenance
    # (checker_execution_status / checker_versions), NOT only from findings — a
    # zero-finding checker still ran and still needs version + execution_status +
    # artifact_digest. A checker absent from the provenance is not required.
    prov = snapshot.scan_provenance
    exec_status = dict(prov.checker_execution_status or {})
    versions = dict(prov.checker_versions or {})
    finding_checkers = {sf.checker_id for sf in snapshot.findings if sf.checker_id}
    required = sorted(set(exec_status) | set(versions) | finding_checkers)
    ad = dict(artifact_digests or {})
    for c in required:
        ver = versions.get(c)
        if not isinstance(ver, str) or not ver.strip():
            issues.append(f"NEW_BASELINE_CHECKER_VERSION_REQUIRED:{c}")
        es = exec_status.get(c)
        if not isinstance(es, str) or not es.strip():
            issues.append(f"NEW_BASELINE_EXECUTION_STATUS_REQUIRED:{c}")
        v = ad.get(c)
        if not isinstance(v, str) or not _ARTIFACT_DIGEST_RE.fullmatch(v):
            issues.append(f"NEW_BASELINE_ARTIFACT_DIGEST_REQUIRED:{c}")
    if issues:
        return None, tuple(issues)
    md = dataclasses.replace(snapshot.metadata, config_digest=config_digest,
                             ruleset_digest=ruleset_digest)
    prov = dataclasses.replace(snapshot.scan_provenance, artifact_digests=ad)
    sealed = dataclasses.replace(snapshot, metadata=md, scan_provenance=prov)
    return finalize_snapshot(sealed), ()
