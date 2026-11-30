"""Dynamic risk grading + automatic change-risk identification (R1).

Reuses policies/risk-tiering.yaml as the single authority. The executing agent
may PROPOSE a tier but can never lower it below an applicable hard trigger
(master-exec §WP-G: "不得由执行 Agent 自行降低任务风险等级"). The highest
applicable tier wins; insufficient evidence defaults to the safer tier.

R1 hardening (FINAL ACCEPTANCE FIX):
- The risk policy is fail-closed: missing / corrupt / duplicate-key / recursive
  alias / unknown tier / empty hard_triggers all raise RiskPolicyError. An empty
  policy can NEVER produce a trustworthy LOW.
- An illegal proposed_tier or an unknown hard trigger is an explicit error, not
  silently ignored.
- identify_change_risk() derives hard triggers from real change evidence (git
  files, diff content, module boundaries, DDL/DML, contracts, security config,
  production/irreversible markers) so risk does not depend on the caller manually
  passing triggers. Uncertain scope upgrades risk; it never downgrades it.
"""

from __future__ import annotations

import hashlib
import re
import stat
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..finding.identity import canonical_json
from ..loader import RegistryParseError, load_yaml_file
from .runtime_paths import is_runtime_output


class RiskTier:
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"
    ORDER = (LOW, MEDIUM, HIGH, CRITICAL)

    @classmethod
    def rank(cls, tier: str) -> int:
        return cls.ORDER.index(tier) if tier in cls.ORDER else 0

    @classmethod
    def highest(cls, *tiers: str) -> str:
        present = [t for t in tiers if t in cls.ORDER]
        if not present:
            return cls.LOW
        return max(present, key=cls.rank)


class RiskPolicyError(ValueError):
    """The risk policy / proposal is untrustworthy (fail-closed → BLOCKED)."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


_POLICY_PATH = Path(__file__).resolve().parent.parent.parent / "policies" / "risk-tiering.yaml"


def validate_policy(policy: Any) -> List[str]:
    """Structural validation of a risk policy. Returns issue codes (empty=ok)."""
    issues: List[str] = []
    if not isinstance(policy, dict) or not policy:
        return ["RISK_POLICY_EMPTY"]
    hard = policy.get("hard_triggers")
    if not isinstance(hard, dict) or not hard:
        issues.append("RISK_POLICY_NO_HARD_TRIGGERS")
        return issues
    for tier_key, triggers in hard.items():
        tier = str(tier_key).upper()
        if tier not in RiskTier.ORDER:
            issues.append(f"RISK_POLICY_UNKNOWN_TIER:{tier_key}")
        if not isinstance(triggers, list) or not triggers:
            issues.append(f"RISK_POLICY_EMPTY_TRIGGERS:{tier_key}")
            continue
        for trig in triggers:
            if not isinstance(trig, str) or not trig.strip():
                issues.append(f"RISK_POLICY_INVALID_TRIGGER:{tier_key}")
    return issues


def load_risk_policy(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load + validate the risk policy. Fail-closed: raises RiskPolicyError.

    Never returns {} on a missing/corrupt policy — an empty policy must not be
    able to yield a trustworthy LOW judgement (R1-B).
    """
    p = path or _POLICY_PATH
    try:
        policy = load_yaml_file(p)
    except RegistryParseError as exc:
        raise RiskPolicyError(f"RISK_POLICY_{exc.code}", exc.message) from exc
    issues = validate_policy(policy)
    if issues:
        raise RiskPolicyError(issues[0], "; ".join(issues))
    return policy


def known_triggers(policy: Dict[str, Any]) -> set:
    hard = policy.get("hard_triggers", {}) if isinstance(policy, dict) else {}
    out = set()
    for triggers in hard.values():
        for trig in triggers or []:
            if isinstance(trig, str):
                out.add(trig)
    return out


def assess_risk(proposed_tier: str, triggered_hard_triggers: Iterable[str],
                policy: Optional[Dict[str, Any]] = None,
                uncertain: bool = False) -> Dict[str, Any]:
    """Return the effective tier + the triggers that forced it.

    proposed_tier            — the agent's proposal (a floor, never a ceiling).
    triggered_hard_triggers  — keys present in policy.hard_triggers.* that the
                               change actually matches. An unknown key is an
                               explicit error (R1-B), never silently ignored.
    uncertain                — when evidence is insufficient, bump to the safer
                               tier for consequential actions (policy rule).

    Raises RiskPolicyError on an illegal proposal, an untrustworthy policy, or
    an unknown trigger. The effective tier is never below the proposal.
    """
    proposed = str(proposed_tier).strip().upper()
    if proposed not in RiskTier.ORDER:
        raise RiskPolicyError("ILLEGAL_PROPOSED_TIER",
                              f"proposed_tier must be one of {RiskTier.ORDER}; got {proposed_tier!r}")
    if policy is None:
        policy = load_risk_policy()
    issues = validate_policy(policy)
    if issues:
        raise RiskPolicyError(issues[0], "; ".join(issues))

    known = known_triggers(policy)
    triggers = list(triggered_hard_triggers or [])
    for trig in triggers:
        if trig not in known:
            raise RiskPolicyError("UNKNOWN_TRIGGER",
                                  f"hard trigger {trig!r} is not defined in risk-tiering.yaml")

    hard = policy.get("hard_triggers", {})
    forced = []
    for tier_key, tier_triggers in hard.items():
        tier = str(tier_key).upper()
        if tier not in RiskTier.ORDER:
            continue
        for trig in tier_triggers or []:
            if trig in triggers:
                forced.append(tier)
    effective = RiskTier.highest(proposed, *forced)
    if uncertain and RiskTier.rank(effective) < RiskTier.rank(RiskTier.HIGH):
        effective = RiskTier.HIGH
    return {
        "proposed_tier": proposed,
        "effective_tier": effective,
        "forced_by": sorted(set(forced)),
        "downgraded": RiskTier.rank(effective) < RiskTier.rank(proposed),
        "uncertain": uncertain,
    }


# --- Automatic change-risk identification (R1-A) -----------------------------
# Generic, evidence-based heuristics mapping change signals to the hard-trigger
# keys defined in risk-tiering.yaml. No project-specific hardcoding. The result
# is a FLOOR of triggers; assess_risk takes the highest applicable tier, so the
# executing agent cannot lower risk by proposing LOW.

_SQL_DDL = re.compile(r"\b(CREATE|ALTER|DROP|TRUNCATE|RENAME)\s+(TABLE|INDEX|DATABASE|SCHEMA)\b", re.I)
_SQL_DML = re.compile(r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|MERGE\s+INTO)\b", re.I)
_SQL_DESTRUCTIVE = re.compile(r"\b(DROP\s+(TABLE|DATABASE|SCHEMA)|TRUNCATE\s+TABLE|DELETE\s+FROM)\b", re.I)
_MIGRATION_PATH = re.compile(r"(migration|flyway|liquibase|changelog|/db/|schema\.sql)", re.I)
_AUTH_PATH = re.compile(r"(security|auth|permission|rbac|acl|login|credential|shiro|jwt)", re.I)
_AUTH_DIFF = re.compile(r"(@PreAuthorize|@Secured|SecurityConfig|permitAll|hasRole|hasAuthority|"
                        r"password|secret|token|AuthenticationManager|@PermitAll)", re.I)
_SECURITY_DISABLE = re.compile(r"(permitAll|csrf\(\)\.disable|security\.enabled\s*[:=]\s*false|"
                               r"@PermitAll|disableSecurity|cors\(\)\.disable)", re.I)
_CONTRACT_PATH = re.compile(r"(/api/|/dto/|controller|contract|/event/|\.proto|openapi|swagger|"
                            r"/feign/|/rpc/|resources?/.*\.ya?ml)", re.I)
_CONTRACT_DIFF = re.compile(r"(@RequestMapping|@GetMapping|@PostMapping|@PutMapping|@DeleteMapping|"
                            r"\binterface\s+\w+|@PathVariable|@RequestBody|message\s+\w+\s*\{|"
                            r"\brpc\s+\w+|service\s+\w+\s*\{)", re.I)
_DEP_MANIFEST = re.compile(r"(pom\.xml|package\.json|build\.gradle|go\.mod|requirements\.txt|"
                           r"Cargo\.toml|build\.gradle\.kts|pyproject\.toml)$", re.I)
_DEP_DIFF = re.compile(r"(<version>|\"version\"|implementation\s|api\s|dependency|"
                       r"require\(|^\s*[\w.-]+\s*=\s*\"?\d)", re.I | re.M)
_SENSITIVE = re.compile(r"(pii|personal_data|id_card|idcard|bank_account|salary|medical|gdpr|"
                        r"confidential|regulated|encrypt)", re.I)
_PRIVILEGE = re.compile(r"\b(GRANT|REVOKE|CREATE\s+ROLE|ALTER\s+ROLE|superuser|chmod\s+777|"
                        r"ADMIN|root\s*privilege)\b", re.I)
_IRREVERSIBLE = re.compile(r"(rm\s+-rf|DROP\s+DATABASE|deploy\s+--prod|production\s+release|"
                           r"publish\s+-- irreversible|force\s+push|git\s+push\s+--force)", re.I)


def _module_of(path: str, modules: Optional[Iterable[Any]]) -> Optional[str]:
    if not modules:
        return None
    best = None
    for m in modules:
        mp = getattr(m, "module_path", None)
        mid = getattr(m, "module_id", None)
        if mp is None:
            continue
        prefix = str(mp).replace("\\", "/").rstrip("/") + "/"
        norm = path.replace("\\", "/")
        if norm.startswith(prefix) or norm == str(mp).replace("\\", "/"):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, mid)
    return best[1] if best else None


def identify_change_risk(changed_files: Optional[Iterable[str]] = None,
                         diff_text: str = "",
                         modules: Optional[Iterable[Any]] = None) -> Dict[str, Any]:
    """Derive hard triggers from change evidence (R1-A).

    Returns {triggers, uncertain, evidence}. ``uncertain`` is True when the
    change scope cannot be reliably determined (no files and no diff), which
    assess_risk turns into a safer HIGH floor for consequential actions.
    """
    files = [str(f).replace("\\", "/") for f in (changed_files or [])]
    diff = diff_text or ""
    triggers: List[str] = []
    evidence: List[str] = []

    def hit(trigger: str, why: str):
        if trigger not in triggers:
            triggers.append(trigger)
        evidence.append(why)

    sql_files = [f for f in files if f.lower().endswith(".sql")]
    if sql_files or _SQL_DDL.search(diff) or _SQL_DML.search(diff):
        hit("data_integrity_or_transaction_invariant", "DDL/DML change detected")
    if _SQL_DESTRUCTIVE.search(diff) or any(_SQL_DESTRUCTIVE.search(f) for f in sql_files):
        hit("destructive_production_data_change", "destructive SQL (DROP/TRUNCATE/DELETE)")
    if any(_MIGRATION_PATH.search(f) for f in files):
        hit("data_integrity_or_transaction_invariant", "migration/schema file changed")

    if any(_AUTH_PATH.search(f) for f in files) or _AUTH_DIFF.search(diff):
        hit("authentication_or_authorization_semantics", "auth/security surface changed")
    if _SECURITY_DISABLE.search(diff):
        hit("disabling_security_control", "security control disabled")
    if _PRIVILEGE.search(diff):
        hit("broad_live_privilege_change", "broad privilege/role change")

    if any(_CONTRACT_PATH.search(f) for f in files) or _CONTRACT_DIFF.search(diff):
        hit("public_contract_breaking_change", "API/DTO/event contract surface changed")

    if any(_DEP_MANIFEST.search(f) for f in files) and _DEP_DIFF.search(diff):
        hit("major_runtime_or_dependency_upgrade", "dependency manifest version change")

    if _SENSITIVE.search(diff) or any(_SENSITIVE.search(f) for f in files):
        hit("sensitive_data_processing_change", "sensitive/regulated data surface")

    if _IRREVERSIBLE.search(diff):
        hit("irreversible_production_action", "irreversible/production action marker")

    touched_modules = {m for m in (_module_of(f, modules) for f in files) if m}
    if len(touched_modules) > 1:
        hit("cross_module_boundary_change",
            f"change spans modules: {', '.join(sorted(touched_modules))}")

    uncertain = changed_files is None and not diff.strip()
    if uncertain:
        evidence.append("no change evidence supplied; scope UNKNOWN → safer tier")
    return {"triggers": triggers, "uncertain": uncertain, "evidence": evidence}


def _is_engine_output(path: str) -> bool:
    """True for AEGIS's OWN runtime output (assessments / evidence / state subtree).

    These are generated by the governance run itself, not part of the change under
    review. They must never enter the change digest, or every run would mutate the
    digest and no externally-issued approval could ever bind (R1-B-02). The state
    subtree (runs/quarantine/ci/lock/backups) is runtime output too (WP-03). Real
    governance CONFIG changes (policies/, governance/*.yaml) are NOT excluded.
    The single authority for runtime prefixes is core.engine.runtime_paths.
    """
    return is_runtime_output(path)


def _status_label(xy: str, in_git: bool) -> str:
    """Normalize a porcelain XY code into a stable change-status label (F3)."""
    if not in_git:
        return "supplied"
    x, y = (xy + "  ")[:2]
    if x == "?" and y == "?":
        return "untracked"
    if "U" in (x, y) or (x == "A" and y == "A") or (x == "D" and y == "D"):
        return "conflict"
    if x == "R" or y == "R":
        return "renamed"
    if x == "D" or y == "D":
        return "deleted"
    if x == "A":
        return "added"
    if x in "MTC" and y in "MTC":
        return "staged+unstaged"
    if x in "MTC":
        return "staged"
    if y in "MTC":
        return "unstaged"
    return "changed"


def _snapshot_manifest(root: Path, files: List[str],
                       status_map: Dict[str, str]) -> Tuple[List[Dict[str, Any]], bool, bool]:
    """Per-file content manifest from a single consistent snapshot (F3).

    Each entry binds path + status + file mode + sha256 of the ACTUAL bytes, so
    untracked / new / binary / renamed / mode-only changes all move the digest.
    Deleted files use a stable marker; unreadable files are NEVER silently skipped
    (they force ``unreadable`` -> uncertain). A file mutating between the pre-read
    and post-read stat forces ``unstable`` (TOCTOU). Engine output is excluded by
    the caller. Returns (manifest, unstable, unreadable).
    """
    manifest: List[Dict[str, Any]] = []
    unstable = False
    unreadable = False
    for p in files:
        fp = root / p
        in_git = p in status_map
        xy = status_map.get(p, "")
        entry: Dict[str, Any] = {"path": p, "status": _status_label(xy, in_git),
                                 "mode": "", "sha256": ""}
        if not fp.exists():
            if "D" in xy:
                entry["status"] = "deleted"
                entry["sha256"] = "deleted"
            else:
                entry["sha256"] = "absent"
            manifest.append(entry)
            continue
        if fp.is_dir():
            # A collapsed untracked directory: bind the aggregate content of its
            # files (never silently skip, never falsely flag unreadable).
            h = hashlib.sha256()
            for sub in sorted(fp.rglob("*")):
                if sub.is_file():
                    try:
                        h.update(sub.relative_to(fp).as_posix().encode("utf-8"))
                        h.update(sub.read_bytes())
                    except OSError:
                        unreadable = True
            entry["sha256"] = h.hexdigest()
            entry["mode"] = "dir"
            manifest.append(entry)
            continue
        try:
            st_before = fp.stat()
            data = fp.read_bytes()
            st_after = fp.stat()
            if (st_before.st_size, st_before.st_mtime_ns) != \
                    (st_after.st_size, st_after.st_mtime_ns):
                unstable = True
            entry["mode"] = oct(stat.S_IMODE(st_after.st_mode))
            entry["sha256"] = hashlib.sha256(data).hexdigest()
        except OSError:
            entry["sha256"] = "unreadable"
            unreadable = True
        manifest.append(entry)
    manifest.sort(key=lambda e: e["path"])
    return manifest, unstable, unreadable


def resolve_change_evidence(project_root: Any,
                            supplied_files: Optional[Iterable[str]] = None,
                            supplied_diff: str = "",
                            *, trusted_pr: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Ground change evidence in the trusted Git state (R1-A, hardened by F3).

    Externally supplied changed-files/diff are a FLOOR unioned with the real Git
    working-tree / staged / untracked change set; a caller can never SHRINK scope.
    F3: every effective file also enters a per-file content manifest (path + status
    + mode + sha256 of real bytes), so untracked/new/binary/mode changes move the
    digest. Git status is re-sampled after content collection and each file is
    stat-checked before/after read; any mutation (TOCTOU) or unreadable file makes
    the result ``uncertain`` so HIGH/CRITICAL cannot trust a stale snapshot. Git
    command failure / no baseline => uncertain (never a trustworthy LOW).

    WP-01: when a trusted PR context (``trusted_pr`` from the Trusted Change
    Evidence Provider) is present, its verified base..head change set is the
    AUTHORITY unioned on top of the working tree + supplied floor; the PR identity
    (base/head SHA, pr_number, repository_id) enters the evidence and digest. An
    invalid/unverifiable trusted PR context forces ``uncertain`` (fail-closed).
    Absent (None) the historical working-tree behavior is unchanged.

    Returns {files, diff, manifest, uncertain, provenance, ...pr identity}.
    """
    root = Path(project_root)
    supplied = ([str(f).replace("\\", "/") for f in supplied_files]
                if supplied_files is not None else None)

    # WP-01: trusted PR authority (None => local mode, historical behavior).
    pr_present = bool(trusted_pr and trusted_pr.get("present"))
    pr_ok = bool(trusted_pr and trusted_pr.get("ok"))
    pr_files = ([str(f).replace("\\", "/") for f in ((trusted_pr or {}).get("files") or [])]
                if pr_present else [])
    pr_diff = ((trusted_pr or {}).get("diff") or "") if pr_present else ""
    pr_identity = {k: (trusted_pr or {}).get(k, "") for k in
                   ("base_sha", "head_sha", "pr_number", "repository_id",
                    "repository", "workflow_run_id", "run_attempt", "trusted_core_sha")} \
        if pr_present else {}

    def git(*args: str):
        try:
            p = subprocess.run(["git", "-C", str(root), *args],
                               capture_output=True, text=True, timeout=30)
            return p.returncode, p.stdout
        except (OSError, subprocess.TimeoutExpired):
            return 1, ""

    rc, _ = git("rev-parse", "--is-inside-work-tree")
    if rc != 0:
        eff = sorted(f for f in (set(supplied or []) | set(pr_files))
                     if not _is_engine_output(f))
        prov = "no-trusted-baseline"
        if pr_present:
            prov = "trusted-pr+no-baseline" if pr_ok else "trusted-pr-invalid+no-baseline"
        return {"files": eff, "diff": (supplied_diff or "") + "\n" + pr_diff,
                "manifest": [], "uncertain": True, "provenance": prov, **pr_identity}

    status_map: Dict[str, str] = {}
    trusted: set = set()
    rc2, status_out = git("status", "--porcelain", "-uall")
    if rc2 != 0:
        # Git status failed: the change set cannot be trusted -> uncertain.
        eff = sorted(f for f in (set(supplied or []) | set(pr_files))
                     if not _is_engine_output(f))
        prov = "git-status-failed"
        if pr_present:
            prov = "trusted-pr+git-status-failed" if pr_ok else "trusted-pr-invalid+git-status-failed"
        return {"files": eff, "diff": (supplied_diff or "") + "\n" + pr_diff,
                "manifest": [], "uncertain": True, "provenance": prov, **pr_identity}
    for line in status_out.splitlines():
        if len(line) > 3:
            xy = line[:2]
            path = line[3:].strip()
            if " -> " in path:  # rename: take the destination
                path = path.split(" -> ")[-1]
            path = path.strip('"').replace("\\", "/")
            trusted.add(path)
            status_map[path] = xy
    rc3, diff_head = git("diff", "HEAD")
    if rc3 != 0:  # no HEAD yet (fresh repo): fall back to working + staged diffs
        _, d1 = git("diff")
        _, d2 = git("diff", "--cached")
        diff_head = d1 + "\n" + d2

    eff_files = sorted(f for f in (set(supplied or []) | trusted | set(pr_files))
                       if not _is_engine_output(f))
    eff_diff = pr_diff + "\n" + (supplied_diff or "") + "\n" + diff_head
    manifest, unstable, unreadable = _snapshot_manifest(root, eff_files, status_map)
    # TOCTOU guard: re-sample Git status; any drift during collection => uncertain.
    rc2b, status_out_b = git("status", "--porcelain", "-uall")
    if rc2b != 0 or status_out_b != status_out:
        unstable = True
    uncertain = unstable or unreadable
    provenance = "git+supplied" if not uncertain else "git+supplied(unstable)"
    if pr_present:
        # WP-01: an invalid/unverifiable trusted PR context can never be trusted.
        if not pr_ok:
            uncertain = True
        base_prov = "trusted-pr+git+supplied" if pr_ok else "trusted-pr-invalid+git+supplied"
        provenance = base_prov if not uncertain else base_prov + "(unstable)"
    return {"files": eff_files, "diff": eff_diff, "manifest": manifest,
            "uncertain": uncertain, "provenance": provenance, **pr_identity}


def change_evidence_digest(ev: Dict[str, Any]) -> str:
    """Canonical digest of the REAL change evidence (R1-B-02).

    An approval binds this digest, so it authorizes exactly the change set that
    was reviewed. If the actual Git change differs after approval, the recomputed
    digest no longer matches and the approval is invalid (must re-approve). This
    is derived from resolve_change_evidence output — never an agent-declared string.
    """
    payload = {"files": sorted(str(f) for f in (ev.get("files") or [])),
               "diff": ev.get("diff") or "",
               "manifest": ev.get("manifest") or []}
    # WP-01: bind the trusted PR identity into the digest when present (additive;
    # local runs without a PR context keep the historical payload/digest unchanged).
    pr_keys = {k: ev[k] for k in ("base_sha", "head_sha", "pr_number", "repository_id")
               if ev.get(k)}
    if pr_keys:
        payload["pr"] = pr_keys
    return "chg1:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
