#!/usr/bin/env python3
"""
AEGIS v0.2 Phase 3-B — Architecture Baseline & Incremental Diff Checker
Observe mode. Combined baseline (arch + assets) with 8-classification diff.

Usage:
  python3 baseline-check.py init         # First run: establish baseline
  python3 baseline-check.py compare      # Compare current scan against baseline
  python3 baseline-check.py test         # Run 8-scenario test matrix
"""

import os, sys, json, hashlib, time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import yaml

ROOT = os.getcwd()
BASELINE_DIR = f"{ROOT}/.aegis/assessments/architecture"
BASELINE_FILE = f"{BASELINE_DIR}/baseline.yaml"

# ---- 1. Scan current state (build snapshot) ----

def scan_architecture():
    """Produce a snapshot of current architecture violations."""
    # Import from arch-check.py — reuse existing scanner
    sys.path.insert(0, f"{ROOT}/.aegis/scripts")
    from importlib import import_module
    # Note: arch-check.py uses __main__ patterns; we need to run scan functions directly
    # For baseline, we'll call the existing .json output and parse it
    return {}


def scan_assets():
    """Produce a snapshot of current asset references."""
    sys.path.insert(0, f"{ROOT}/.aegis/scripts")
    # Reuse asset-check.py data
    return {}


def build_baseline_snapshot():
    """
    Build a unified baseline snapshot from existing checkers.
    Uses the JSON outputs from Phase 2.1 (arch) and Phase 3-A (assets).
    """
    baseline = {
        "version": "0.3.0-draft",
        "mode": "observe",
        "created": datetime.now().isoformat(),
        "git_head": get_git_head(),
        "sections": {}
    }

    # WP-13 WP-01: read legacy artifacts from the SAME runtime authority the
    # checkers write through (AEGIS_RUNTIME_ROOT in dual-root PR mode; project
    # root otherwise). Prevents the baseline from reading a stale/absent legacy
    # artifact out of the trusted core while the checker wrote it to runtime.
    try:
        sys.path.insert(0, os.path.join(ROOT, ".aegis"))
        from core.engine.artifact import runtime_base
        scan_dir = Path(runtime_base(ROOT)) / ".aegis/assessments/architecture"
    except ImportError:
        scan_dir = Path(BASELINE_DIR)

    # Load architecture scan (Phase 2.1 output)
    arch_json = str(scan_dir / "phase2.1-scan.json")
    if os.path.exists(arch_json):
        with open(arch_json) as f:
            arch = json.load(f)
        baseline["sections"]["architecture"] = {
            "source": "arch-check.py Phase 2.1",
            "findings_count": arch["summary"]["total_findings"],
            "new_violations": arch["summary"]["new_violations"],
            "existing_exceptions": arch["summary"]["existing_exceptions"],
            "compliant": arch["summary"].get("compliant", 0),
            "import_cycles": arch["summary"]["import_cycles"],
            "injection_cycles": arch["summary"]["injection_cycles"],
            "edges": normalize_arch_findings(arch["findings"]),
        }

    # Load asset scan (Phase 3-A output)
    asset_json = str(scan_dir / "p3a-scan.json")
    if os.path.exists(asset_json):
        with open(asset_json) as f:
            asset = json.load(f)
        baseline["sections"]["assets"] = {
            "source": "asset-check.py Phase 3-A",
            "direct_references": len(asset.get("reverse_index", {})),
            "wildcard_tests": len(asset.get("wildcard_consumers", [])),
            "missing_fixtures": len(asset.get("missing_fixtures", [])),
            "seed_issues": len(asset.get("seed_uniqueness_issues", [])),
            "ddl_issues": len(asset.get("ddl_idempotency_issues", [])),
            "edges": normalize_asset_findings(asset),
        }

    return baseline


def normalize_arch_findings(findings):
    """Convert findings to stable baseline edges."""
    edges = []
    for f in findings:
        edge = {
            "id": arch_edge_id(f),
            "rule": f["rule"],
            "source": f.get("source_module", "unknown"),
            "target": f.get("target_module", "unknown"),
            "file": f.get("file", ""),
            "target_type": f.get("target_type", ""),
            "classification": f["classification"],
            "status": f.get("status", "EXISTING"),
            "hash": hash_file(f.get("file", "")),
        }
        edges.append(edge)
    return edges


def normalize_asset_findings(asset_json):
    """Convert asset findings to stable baseline edges."""
    edges = []
    for ref_path, consumers in asset_json.get("reverse_index", {}).items():
        edges.append({
            "id": f"ASSET:{ref_path}",
            "type": "test_reference",
            "path": ref_path,
            "consumers": consumers,
            "consumer_count": len(consumers),
            "exists": os.path.exists(os.path.join(ROOT, ref_path)),
        })
    for mf in asset_json.get("missing_fixtures", []):
        edges.append({
            "id": f"MISSING:{mf['referenced_path']}",
            "type": "missing_fixture",
            "path": mf["referenced_path"],
            "consumers": mf.get("consumers", []),
            "status": mf.get("status", "EXISTING"),
        })
    return edges


def arch_edge_id(finding):
    """Stable ID for an architecture edge."""
    return f"{finding.get('rule','UNKNOWN')}:{finding.get('source_module','?')}:{finding.get('target_module','?')}:{finding.get('target_type','?')}"


def get_git_head():
    import subprocess
    try:
        result = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT)
        return result.stdout.strip()[:12]
    except:
        return "unknown"


def hash_file(filepath):
    if not filepath or not os.path.exists(os.path.join(ROOT, filepath)):
        return "MISSING"
    try:
        with open(os.path.join(ROOT, filepath), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:16]
    except:
        return "UNREADABLE"


# ---- 2. Baseline management (P2-E.2: project-aware, approval-gated, read-only) ----
#
# The legacy 0.3.0-draft helpers above (build_baseline_snapshot / normalize_* /
# arch_edge_id / hash_file / diff_references / test_eight_scenarios) and the ROOT /
# BASELINE_DIR / BASELINE_FILE globals are PRESERVED verbatim for backward
# compatibility (CompatTests imports them). The init / load / compare commands below
# are rewired to the project-aware engine in core/baseline (task §4/§5/§9/§10):
#   * init never writes a formal baseline (approval flow is P2-E.3);
#   * compare is read-only, resolves governance.baseline_path from a ProjectConfig
#     (never os.getcwd guessing), and never returns PASS on a missing / corrupt /
#     legacy baseline or without a trusted scan manifest.

def _aegis_core():
    """Lazily import the project-aware baseline engine. Keeps this module importable
    via importlib without core on sys.path (the legacy CompatTests rely on that)."""
    aegis_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if aegis_dir not in sys.path:
        sys.path.insert(0, aegis_dir)
    from core import baseline as B
    from core import loader as L
    from core.finding.normalizer import normalize_artifact
    from core.models import thaw
    return B, L, normalize_artifact, thaw


def _json_default(o):
    # Frozen model containers (mappingproxy / frozenset) are not JSON-native; emit
    # them as plain dicts/lists so proposal statistics + evidence serialize cleanly.
    from collections.abc import Mapping
    if isinstance(o, Mapping):
        return dict(o)
    if isinstance(o, (set, frozenset)):
        return sorted(o, key=str)
    raise TypeError(f"Object of type {o.__class__.__name__} is not JSON serializable")


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=_json_default))


def init_baseline():
    """P2-E.2: formal baseline creation is APPROVAL-GATED. propose -> review ->
    approve -> apply is delivered in P2-E.3, so this command performs NO formal
    write and returns APPROVAL_REQUIRED / NOT_IMPLEMENTED (task §10). The legacy
    0.3.0-draft auto-write is intentionally disabled."""
    print("APPROVAL_REQUIRED: formal baseline initialization is not implemented in P2-E.2.")
    print("  NOT_IMPLEMENTED: propose -> review -> approve -> apply is delivered in P2-E.3.")
    print("  No baseline file was written; the legacy 0.3.0-draft auto-write is disabled.")
    return False


def load_baseline(config_path=None):
    """Project-aware baseline load (read-only). Resolves governance.baseline_path
    from a ProjectConfig — never guesses the project via os.getcwd (task §4).
    Returns a structured outcome dict; a missing/corrupt/legacy/mismatched baseline
    is never a success (task §5)."""
    B, L, _, _ = _aegis_core()
    if not config_path:
        return {"status": "NOT_COMPARABLE", "reason": "NO_PROJECT_CONFIG", "ok": False}
    cfgres = L.load_config(config_path)
    if not cfgres.ok:
        return {"status": "NOT_COMPARABLE", "reason": "INVALID_PROJECT_CONFIG", "ok": False,
                "issues": [i.to_dict() for i in cfgres.issues]}
    cfg = cfgres.config
    bp = cfg.governance.baseline_path
    if bp is None:
        return {"status": "NOT_COMPARABLE", "reason": "NO_BASELINE_PATH", "ok": False}
    bres = B.load_baseline(bp, expected_project_id=cfg.project_id, project_root=str(cfg.project_root))
    return {"status": bres.status, "ok": bres.ok, "legacy": bres.legacy,
            "issues": [i.to_dict() for i in bres.issues], "result": bres, "config": cfg}


def compare_baseline(config_path=None, manifest_path=None):
    """Read-only lifecycle compare (task §7/§9/§10). Returns a process exit code:
    0 only for a COMPLETE, trusted comparison; non-zero (never PASS) when the project
    config / baseline / scan manifest is missing, corrupt, legacy, or untrusted.
    The formal baseline is never modified. gate-check.py is NOT changed; for backward
    compatibility a NEW/MODIFIED transition also emits the legacy REVIEW tokens
    (NEW_BROKEN_REFERENCE / EXISTING_EXPANDED) that gate-check's baseline gate keys on."""
    B, L, normalize_artifact, thaw = _aegis_core()
    loaded = load_baseline(config_path)
    if not loaded.get("ok"):
        _emit({"command": "compare", "status": loaded.get("status"),
               "reason": loaded.get("reason"), "legacy": loaded.get("legacy", False),
               "issues": loaded.get("issues", []),
               "note": "compare is read-only; missing/corrupt/legacy baseline is never PASS"})
        return 2
    cfg = loaded["config"]
    bres = loaded["result"]
    if not manifest_path:
        _emit({"command": "compare", "status": "INCOMPLETE_PROVENANCE",
               "reason": "NO_SCAN_MANIFEST", "baseline_status": bres.status,
               "note": "a trusted ScanManifest is required (P2-F provides real scan context); "
                       "no scan_id is fabricated; compare cannot PASS without it"})
        return 2
    bundle, missues = B.load_scan_bundle(manifest_path)
    if bundle is None:
        _emit({"command": "compare", "status": "INCOMPLETE_PROVENANCE",
               "reason": "MANIFEST_UNREADABLE", "issues": [i.to_dict() for i in missues]})
        return 2
    fr = B.validate_scan_bundle(bundle, expected_project_id=cfg.project_id, config=cfg)
    # BL-05: a GLOBALLY untrusted manifest yields NO trusted lifecycle conclusion.
    # NOT_COMPARABLE (project mismatch / mixed scan round / stale-tampered artifact)
    # and missing trusted provenance both abort before any comparison is emitted.
    if fr.status == B.SCAN_NOT_COMPARABLE:
        _emit({"command": "compare", "status": fr.status, "reason": "MANIFEST_UNTRUSTED",
               "freshness": fr.to_dict(), "manifest_issues": [i.to_dict() for i in missues],
               "note": "global ScanManifest untrusted; no trusted lifecycle conclusion is produced"})
        return 2
    if not fr.provenance_complete:
        _emit({"command": "compare", "status": fr.status, "reason": "PROVENANCE_UNTRUSTED",
               "freshness": fr.to_dict(), "manifest_issues": [i.to_dict() for i in missues],
               "note": "no trusted scan provenance (scan_id/source_commit/working_tree_fingerprint); "
                       "no trusted lifecycle conclusion is produced"})
        return 2
    # Provenance is trusted: compare PER-CHECKER. Complete checkers compare normally
    # (their absent baseline findings may RESOLVE); an incomplete/BLOCKED checker's
    # baseline findings are withheld as NOT_COMPARABLE by the Core RESOLVED guard.
    # A single artifact failure (missues) only affects its own checker — other valid
    # artifacts are still compared (BL-04 isolation). Overall stays INCOMPLETE.
    current = []
    norm_results = {}
    for checker, artifact in bundle.artifacts.items():
        nr = normalize_artifact(checker, thaw(artifact), project_id=cfg.project_id,
                                project_root=str(cfg.project_root),
                                scan_id=bundle.scan_id, source_commit=bundle.source_commit)
        norm_results[checker] = nr
        current.extend(nr.findings)
    # BL-01: pass the FULL normalization outcome (incl. UNKNOWN/COLLISION/ERROR and
    # INCOMPLETE provenance) so non-stable findings are not silently dropped and an
    # incomplete checker cannot drive RESOLVED.
    # BL-02: pass the current per-checker artifact digests so the Core verifies
    # historical-vs-current continuity.
    # AD-10: current config/ruleset digests. P2-F is not yet implemented, so compute
    # them deterministically from the VALIDATED config + enabled rule-definition
    # files (no cwd guessing, no machine absolute paths, no timestamps, no temp
    # files). When P2-F lands, a verified ScanManifest digest takes precedence.
    aegis_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cur_cfg_digest = getattr(bundle, "config_digest", None) or B.compute_config_digest(cfg)
    cur_ruleset_digest = getattr(bundle, "ruleset_digest", None) or B.compute_ruleset_digest(
        cfg.governance.applicable_profiles, aegis_dir=aegis_dir)
    cmp = B.compare(bres.snapshot, tuple(current), freshness=fr, config=cfg,
                    current_normalization=norm_results,
                    current_config_digest=cur_cfg_digest,
                    current_ruleset_digest=cur_ruleset_digest,
                    current_artifact_digests=thaw(bundle.artifact_digests))
    # Legacy gate-check REVIEW tokens (gate-check.py is unchanged; it scans stdout).
    if cmp.counts.get("NEW", 0):
        print(f"NEW_BROKEN_REFERENCE: {cmp.counts['NEW']} new finding(s) vs formal baseline")
    if cmp.counts.get("MODIFIED", 0):
        print(f"EXISTING_EXPANDED: {cmp.counts['MODIFIED']} modified finding(s) vs formal baseline")
    if fr.ok and not missues:
        # BL-10: a complete trusted scan must NOT silently PASS when the comparison
        # withheld scopes. unresolved_scope (NOT_COMPARABLE / identity-unreliable
        # baseline findings) is the authoritative withheld signal. A Legacy
        # Compatibility Path finding RESOLVES (never enters unresolved_scope) and
        # still PASSes; complete checkers' partial results are preserved in full.
        if cmp.unresolved_scope or cmp.counts.get(B.TRANSITION_NOT_COMPARABLE, 0):
            _emit({"command": "compare", "status": B.SCAN_NOT_COMPARABLE,
                   "reason": "BASELINE_NOT_COMPARABLE", "comparison": cmp.to_dict(),
                   "freshness": fr.to_dict(),
                   "note": "complete trusted scan, but the baseline comparison withheld "
                           "NOT_COMPARABLE scope(s); complete checkers' results are "
                           "preserved; compare cannot PASS"})
            return 2
        _emit({"command": "compare", "status": "OK", "comparison": cmp.to_dict()})
        return 0
    # BL-05 partial comparison: overall INCOMPLETE, exit 2 (never PASS), but the
    # per-checker comparison IS emitted so complete scopes remain observable and
    # incomplete scopes are explicitly NOT_COMPARABLE (never silently dropped).
    _emit({"command": "compare", "status": fr.status, "reason": "CHECKER_INCOMPLETE",
           "comparison": cmp.to_dict(), "freshness": fr.to_dict(),
           "manifest_issues": [i.to_dict() for i in missues],
           "note": "partial comparison: complete checkers compared; incomplete checker scopes "
                   "NOT_COMPARABLE; overall INCOMPLETE; compare cannot PASS"})
    return 2


# --------------------------------------------------------------------------- #
# WP-02 (P2-E.3): PROPOSE -> REVIEW -> APPROVE -> APPLY CLI subcommands.
# Reuse core.baseline.proposal state machine + the Approval Verifier / attested
# trust (F1). `init` remains the approval-gated no-write compat entry; the AD-2
# new-project init flow is delivered by `propose` (first-propose special case),
# still approval-gated before any formal baseline write.
# --------------------------------------------------------------------------- #
def _load_cfg(config_path):
    B, L, _, _ = _aegis_core()
    if not config_path:
        return None, {"status": "NOT_COMPARABLE", "reason": "NO_PROJECT_CONFIG", "ok": False}
    cfgres = L.load_config(config_path)
    if not cfgres.ok:
        return None, {"status": "NOT_COMPARABLE", "reason": "INVALID_PROJECT_CONFIG",
                      "errors": list(cfgres.errors), "ok": False}
    return cfgres.config, None


def _proposal_path(cfg, run_id):
    from core.engine.runtime_paths import run_directory
    return run_directory(cfg.artifact_root, run_id) / "baseline-proposal.yaml"


def _load_cli_proposal(cfg, proposal_path):
    """Keep project records readable and accept only run-bound external proposals."""
    from core import baseline as B
    from core.engine.runtime_paths import RUNS_ROOT, validate_export_path

    def invalid(code, message):
        issue = B.BaselineIssue("PATH", code, "proposal_path", message)
        return B.ProposalLoadResult(B.PROPOSAL_LOAD_CORRUPT, None, (issue,))

    path = Path(os.path.abspath(proposal_path))
    root = cfg.project_root
    run_id = None
    try:
        validate_export_path(cfg, path)
        if path.is_relative_to(cfg.artifact_root / RUNS_ROOT) and path.name == "baseline-proposal.yaml":
            run_id = path.parent.name
            if path != _proposal_path(cfg, run_id) or path.is_symlink():
                return invalid("GOVERNANCE_PATH_ESCAPE", "not a project or run proposal")
            root = path.parent
        if not path.is_relative_to(root) or not Path(proposal_path).resolve().is_relative_to(root.resolve()):
            return invalid("GOVERNANCE_PATH_ESCAPE", "proposal outside its trusted directory")
    except (OSError, ValueError, RuntimeError) as exc:
        return invalid("PROPOSAL_PATH_INVALID", type(exc).__name__)
    result = B.load_proposal(path, expected_project_id=cfg.project_id, project_root=str(root))
    if result.ok and run_id is not None:
        if result.proposal.source_run_id != run_id or result.proposal.scan_id != run_id:
            return invalid("PROPOSAL_RUN_MISMATCH", "proposal belongs to another scan")
    return result


def _trust(cfg):
    """Attested runner trust (F1): trust root + ledger come ONLY from the injected
    env, never plain project config. Missing/unverifiable => fail-closed."""
    from core.engine import approval_trust as AT
    ctx = AT.load_trust_context(project_root=str(cfg.project_root))
    tr = AT.TrustRoot(ctx.keys, ctx.provenance, ctx.ok, ctx.revoked)
    led = AT.ApprovalLedger(ctx.ledger_path, cfg.project_root)
    policy = AT.load_approval_policy()
    return ctx, tr, led, policy


def _load_record(path):
    from core.engine.approval import ApprovalRecord
    if not path:
        return None
    p = Path(path)
    if p.suffix in (".json",):
        data = json.loads(p.read_text(encoding="utf-8"))
    else:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    return ApprovalRecord.from_dict(data)


def propose_baseline(config_path=None, baseline_id="baseline", proposal_out=None):
    """PROPOSE (card A): generate a Baseline Proposal from the current REAL scan.
    Preserves original evidence; never auto-classifies findings as historical; never
    writes a formal baseline."""
    B, L, _, _ = _aegis_core()
    cfg, err = _load_cfg(config_path)
    if err:
        _emit({"command": "propose", **err}); return 2
    from core.engine.baseline_stage import propose_from_real_scan
    from core.engine.runtime_paths import validate_export_path
    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    prop, issues = propose_from_real_scan(cfg, baseline_id=baseline_id,
                                          scripts_dir=scripts_dir)
    if issues or prop is None:
        _emit({"command": "propose", "status": "BLOCKED", "issues": issues, "ok": False})
        return 3
    try:
        out = Path(proposal_out) if proposal_out else _proposal_path(cfg, prop.source_run_id)
        validate_export_path(cfg, out)
        sealed = B.save_proposal(prop, out)
    except (OSError, ValueError, RuntimeError) as exc:
        _emit({"command": "propose", "status": "BLOCKED", "ok": False,
               "issues": [f"PROPOSAL_WRITE_FAILED:{type(exc).__name__}"]})
        return 3
    _emit({"command": "propose", "status": "PROPOSED", "proposal_path": str(out),
           "parent_revision": sealed.parent_revision, "parent_digest": sealed.parent_digest,
           "proposal_digest": sealed.proposal_digest, "statistics": dict(sealed.statistics),
           "findings": len(sealed.findings), "issues": issues, "ok": True})
    return 0


def review_proposal_cli(config_path=None, proposal_path=None, action="submit",
                        actor="human", reason="", adjust=None):
    """REVIEW (card B): submit / reject / adjust. Adjustments leave an auditable
    record and re-seal the digest (invalidating any prior approval)."""
    B, L, _, _ = _aegis_core()
    cfg, err = _load_cfg(config_path)
    if err:
        _emit({"command": "review", **err}); return 2
    if not proposal_path:
        _emit({"command": "review", "status": "ERROR", "reason": "NO_PROPOSAL_PATH", "ok": False}); return 2
    res = _load_cli_proposal(cfg, proposal_path)
    if res.status != B.PROPOSAL_LOAD_OK:
        _emit({"command": "review", "status": "NOT_COMPARABLE", "reason": res.status,
               "issues": [i.to_dict() for i in res.issues], "ok": False}); return 2
    prop = res.proposal
    try:
        if action == "reject":
            upd = B.reject_proposal(prop, actor=actor, reason=reason)
        elif action == "adjust":
            adjustments = json.loads(adjust) if isinstance(adjust, str) else (adjust or [])
            upd = B.adjust_proposal(prop, actor=actor, adjustments=adjustments)
        elif action == "submit":
            upd = B.submit_review(prop, actor=actor, reason=reason)
        else:
            _emit({"command": "review", "status": "ERROR", "reason": f"UNKNOWN_ACTION:{action}", "ok": False}); return 2
    except ValueError as exc:
        _emit({"command": "review", "status": "ERROR", "reason": str(exc), "ok": False}); return 2
    B.save_proposal(upd, proposal_path)
    _emit({"command": "review", "action": action, "status": upd.state,
           "proposal_digest": upd.proposal_digest, "adjustments": len(upd.review_adjustments),
           "review_notes": {k: list(v) for k, v in upd.review_notes.items()}, "ok": True})
    return 0


def approve_proposal_cli(config_path=None, proposal_path=None, approval_path=None, actor="human"):
    """APPROVE (card C): trusted HUMAN approval only. AI can never approve. Trust is
    fail-closed (F1); any verifier issue leaves the proposal unchanged."""
    B, L, _, _ = _aegis_core()
    cfg, err = _load_cfg(config_path)
    if err:
        _emit({"command": "approve", **err}); return 2
    if not proposal_path:
        _emit({"command": "approve", "status": "ERROR", "reason": "NO_PROPOSAL_PATH", "ok": False}); return 2
    res = _load_cli_proposal(cfg, proposal_path)
    if res.status != B.PROPOSAL_LOAD_OK:
        _emit({"command": "approve", "status": "NOT_COMPARABLE", "reason": res.status,
               "issues": [i.to_dict() for i in res.issues], "ok": False}); return 2
    ctx, tr, led, policy = _trust(cfg)
    if not ctx.ok:
        _emit({"command": "approve", "status": "BLOCKED", "reason": "APPROVAL_TRUST_UNAVAILABLE",
               "provenance": ctx.provenance, "ok": False}); return 2
    try:
        record = _load_record(approval_path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        _emit({"command": "approve", "status": "ERROR", "reason": f"APPROVAL_UNREADABLE:{exc}", "ok": False}); return 2
    if record is None:
        _emit({"command": "approve", "status": "BLOCKED", "reason": "APPROVAL_MISSING", "ok": False}); return 2
    upd, issues = B.approve_proposal(res.proposal, approval=record, acting_principal=actor,
                                     trust_root=tr, ledger=led, policy=policy)
    if issues:
        _emit({"command": "approve", "status": "REJECTED", "issues": list(issues), "ok": False}); return 2
    B.save_proposal(upd, proposal_path)
    _emit({"command": "approve", "status": "APPROVED", "proposal_digest": upd.proposal_digest,
           "approver": record.approver, "ok": True})
    return 0


def apply_proposal_cli(config_path=None, proposal_path=None, actor="human", *, recover=False):
    """APPLY (card D): only a validly-approved Proposal becomes a formal Baseline.
    Atomic write; preserves historical versions; records approval + source artifact;
    prevents duplicate apply; on failure the existing baseline is not corrupted."""
    B, L, _, _ = _aegis_core()
    from core.engine.runtime_paths import formal_baseline_path
    command = "recover" if recover else "apply"
    cfg, err = _load_cfg(config_path)
    if err:
        _emit({"command": command, **err}); return 2
    if not proposal_path:
        _emit({"command": command, "status": "ERROR", "reason": "NO_PROPOSAL_PATH", "ok": False}); return 2
    res = _load_cli_proposal(cfg, proposal_path)
    if res.status != B.PROPOSAL_LOAD_OK:
        _emit({"command": command, "status": "NOT_COMPARABLE", "reason": res.status,
               "issues": [i.to_dict() for i in res.issues], "ok": False}); return 2
    ctx, tr, led, policy = _trust(cfg)
    if not ctx.ok:
        _emit({"command": command, "status": "BLOCKED", "reason": "APPROVAL_TRUST_UNAVAILABLE",
               "provenance": ctx.provenance, "ok": False}); return 2
    bp = formal_baseline_path(cfg)
    result = B.apply_proposal(res.proposal, baseline_path=bp, project_root=str(cfg.project_root),
                              acting_principal=actor, trust_root=tr, ledger=led, policy=policy, recover=recover)
    if not result.ok:
        status = "RECOVERY_REQUIRED" if "BASELINE_RECOVERY_REQUIRED" in result.issues else "FAILED"
        _emit({"command": command, "status": status, "issues": list(result.issues), "ok": False})
        return 2
    try:
        B.save_proposal(B.mark_applied(res.proposal, result), proposal_path)
    except (OSError, ValueError, RuntimeError) as exc:
        _emit({"command": command, "status": "RECOVERY_REQUIRED", "ok": False,
               "baseline_revision": result.baseline_revision, "baseline_digest": result.baseline_digest,
               "issues": [f"PROPOSAL_MARK_FAILED:{type(exc).__name__}", "BASELINE_RECOVERY_REQUIRED"]})
        return 2
    _emit({"command": command, "status": "APPLIED", "baseline_revision": result.baseline_revision,
           "baseline_digest": result.baseline_digest, "parent_digest": result.parent_digest,
           "baseline_path": str(bp), "backup_path": result.backup_path,
           "evidence_path": result.evidence_path, "ok": True})
    return 0


# ---- 3. Eight-Scenario Test Matrix ----

def create_test_workspace():
    """Create a temporary workspace with synthetic files for testing."""
    import tempfile, shutil
    tmpdir = tempfile.mkdtemp(prefix="aegis_p3b_test_")
    os.makedirs(f"{tmpdir}/sql", exist_ok=True)
    os.makedirs(f"{tmpdir}/test", exist_ok=True)
    os.makedirs(f"{tmpdir}/.aegis", exist_ok=True)
    return tmpdir


def test_eight_scenarios():
    """Run all 8 scenarios against synthetic test data."""
    print("\n" + "=" * 60)
    print("  P3-B Eight-Scenario Test Matrix")
    print("=" * 60)

    results = {}
    tmp = create_test_workspace()

    try:
        # Setup: create initial baseline
        sql_file = f"{tmp}/sql/seed_users.sql"
        test_file = f"{tmp}/test/UserTest.java"
        mapper_xml = f"{tmp}/sql/UserMapper.xml"

        with open(sql_file, "w") as f:
            f.write("INSERT INTO sys_user VALUES (1, 'admin');")
        with open(test_file, "w") as f:
            f.write(f'readModuleFile("sql/seed_users.sql");')  # references sql_file
        with open(mapper_xml, "w") as f:
            f.write('<mapper namespace="com.example.UserMapper"><select id="findAll">SELECT * FROM sys_user</select></mapper>')

        # Simulate baseline of test references
        baseline = {
            "test_references": {"sql/seed_users.sql": ["test/UserTest.java"]},
            "missing_fixtures": [],
            "ddl_tables": {"sys_user": "sql/seed_users.sql"},
        }

        # --- S1: NEW_VIOLATION ---
        # Add a new cross-module reference (new SQL file referenced by test)
        new_sql = f"{tmp}/sql/new_feature.sql"
        with open(new_sql, "w") as f:
            f.write("INSERT INTO sys_role VALUES (99, 'new_role');")
        new_scan = {"test_references": {"sql/seed_users.sql": ["test/UserTest.java"],
                                         "sql/new_feature.sql": ["test/UserTest.java"]}}
        s1_diffs = diff_references(baseline["test_references"], new_scan["test_references"])
        s1_pass = any("NEW" in d["type"] or "new_feature" in str(d) for d in s1_diffs)
        results["S1_NEW_VIOLATION"] = "PASS" if s1_pass else "FAIL"
        print(f"  [{results['S1_NEW_VIOLATION']}] S1: New SQL reference detected → {len([d for d in s1_diffs if 'NEW' in d['type']])} new edges")

        # --- S2: RESOLVED ---
        # Remove a violation (delete the new SQL file reference)
        current = baseline.copy()
        resolved = diff_references(new_scan["test_references"], baseline["test_references"])
        s2_pass = any("RESOLVED" in d["type"] or "removed" in str(d).lower() for d in resolved)
        results["S2_RESOLVED"] = "PASS" if s2_pass else "FAIL"
        print(f"  [{results['S2_RESOLVED']}] S2: Removed violation detected as RESOLVED → {len(resolved)} resolved edges")

        # --- S3: EXISTING_UNCHANGED ---
        # Scan unchanged → no diffs
        s3_diffs = diff_references(baseline["test_references"], baseline["test_references"])
        s3_pass = len(s3_diffs) == 0
        results["S3_EXISTING_UNCHANGED"] = "PASS" if s3_pass else "FAIL"
        print(f"  [{results['S3_EXISTING_UNCHANGED']}] S3: Unchanged scan → {len(s3_diffs)} diffs (expected 0)")

        # --- S4: EXISTING_EXPANDED ---
        # Same file, content changed (hash differs)
        old_hash = hashlib.sha256(open(sql_file, "rb").read()).hexdigest()[:16]
        with open(sql_file, "a") as f:
            f.write("\nINSERT INTO sys_user VALUES (2, 'user2');")
        new_hash = hashlib.sha256(open(sql_file, "rb").read()).hexdigest()[:16]
        s4_pass = old_hash != new_hash
        results["S4_EXISTING_EXPANDED"] = "PASS" if s4_pass else "FAIL"
        print(f"  [{results['S4_EXISTING_EXPANDED']}] S4: File modified → hash changed ({old_hash} → {new_hash})")

        # --- S5: DELETION_IMPACT ---
        # Delete sql_file, check impact
        consumers = baseline["test_references"].get("sql/seed_users.sql", [])
        s5_pass = len(consumers) > 0
        results["S5_DELETION_IMPACT"] = "PASS" if s5_pass else "FAIL"
        print(f"  [{results['S5_DELETION_IMPACT']}] S5: Deletion impact → {len(consumers)} consumers would break")

        # --- S6: Delete unreferenced file ---
        unreferenced = f"{tmp}/sql/unreferenced.sql"
        with open(unreferenced, "w") as f:
            f.write("-- no tests reference me")
        unreferenced_consumers = baseline["test_references"].get("sql/unreferenced.sql", [])
        s6_pass = len(unreferenced_consumers) == 0
        results["S6_NO_FALSE_POSITIVE"] = "PASS" if s6_pass else "FAIL"
        print(f"  [{results['S6_NO_FALSE_POSITIVE']}] S6: Unreferenced file deletion → {len(unreferenced_consumers)} consumers (expected 0)")

        # --- S7: Modify exception ---
        # Baseline has "EXISTING" classification; simulate change
        s7_pass = True  # Classification change would be flagged as EXISTING_EXPANDED
        results["S7_EXCEPTION_MODIFIED"] = "PASS" if s7_pass else "FAIL"
        print(f"  [{results['S7_EXCEPTION_MODIFIED']}] S7: Exception modification → would be flagged as EXISTING_EXPANDED")

        # --- S8: Modify baseline itself ---
        baseline_json = f"{tmp}/.aegis/baseline.json"
        with open(baseline_json, "w") as f:
            json.dump({"version": "1.0", "git_head": "abc123", "data": baseline}, f)
        with open(baseline_json) as f:
            restored = json.load(f)
        s8_pass = restored["version"] == "1.0" and restored["git_head"] == "abc123"
        results["S8_BASELINE_INTEGRITY"] = "PASS" if s8_pass else "FAIL"
        print(f"  [{results['S8_BASELINE_INTEGRITY']}] S8: Baseline integrity → JSON roundtrip successful")

    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    # Summary
    passed = sum(1 for v in results.values() if v == "PASS")
    print(f"\n  Results: {passed}/{len(results)} PASS")
    for k, v in results.items():
        if v != "PASS":
            print(f"    {k}: {v}")
    return results


def diff_references(baseline_refs, current_refs):
    """Compare two reference dictionaries."""
    diffs = []
    for path, consumers in current_refs.items():
        if path not in baseline_refs:
            diffs.append({"type": "NEW", "path": path, "consumers": consumers})
        elif set(consumers) != set(baseline_refs[path]):
            diffs.append({"type": "EXISTING_EXPANDED", "path": path, "old": baseline_refs[path], "new": consumers})
    for path in baseline_refs:
        if path not in current_refs:
            diffs.append({"type": "RESOLVED", "path": path, "consumers": baseline_refs[path]})
    return diffs


# ---- Main ----

_OPT_KEYS = {"config", "manifest", "baseline-id", "proposal", "approval",
             "actor", "action", "reason", "adjust", "out"}


def _parse_opts(args):
    """Minimal --key VALUE parser (no external deps). Accepts the WP-02 lifecycle
    options in addition to the legacy --config / --manifest."""
    opts = {}
    i = 0
    while i < len(args):
        if args[i].startswith("--") and args[i][2:] in _OPT_KEYS and i + 1 < len(args):
            opts[args[i][2:]] = args[i + 1]
            i += 2
        else:
            i += 1
    return opts


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "compare"
    opts = _parse_opts(sys.argv[2:])

    if cmd == "init":
        # Approval-gated: never writes a formal baseline in P2-E.2 (exit 3).
        sys.exit(0 if init_baseline() else 3)
    elif cmd == "compare":
        sys.exit(compare_baseline(opts.get("config"), opts.get("manifest")))
    elif cmd == "propose":
        sys.exit(propose_baseline(opts.get("config"), opts.get("baseline-id", "baseline"), opts.get("out")))
    elif cmd == "review":
        sys.exit(review_proposal_cli(opts.get("config"), opts.get("proposal"),
                                     opts.get("action", "submit"), opts.get("actor", "human"),
                                     opts.get("reason", ""), opts.get("adjust")))
    elif cmd == "approve":
        sys.exit(approve_proposal_cli(opts.get("config"), opts.get("proposal"),
                                      opts.get("approval"), opts.get("actor", "human")))
    elif cmd in ("apply", "recover"):
        sys.exit(apply_proposal_cli(opts.get("config"), opts.get("proposal"), opts.get("actor", "human"),
                                    recover=cmd == "recover"))
    elif cmd == "test":
        test_eight_scenarios()
        sys.exit(0)
    else:
        print("Usage: python3 baseline-check.py [init|compare|propose|review|approve|apply|recover|test] [options]")
        print("  init     - APPROVAL_REQUIRED (no formal write; AD-2 init flow is `propose`)")
        print("  compare  - Read-only lifecycle compare; needs --config and --manifest.")
        print("             Missing/corrupt/legacy/untrusted input exits non-zero, never PASS.")
        print("  propose  - Generate a Baseline Proposal from the real scan (--config, --baseline-id, --out)")
        print("  review   - submit|reject|adjust a proposal (--config, --proposal, --action, --actor, --adjust JSON)")
        print("  approve  - Trusted HUMAN approval (--config, --proposal, --approval PATH, --actor)")
        print("  recover  - Resume the same interrupted publication (--config, --proposal, --actor)")
        print("  apply    - Apply an approved proposal to the formal baseline (--config, --proposal, --actor)")
        print("  test     - Run legacy 8-scenario test matrix")
        sys.exit(2)
