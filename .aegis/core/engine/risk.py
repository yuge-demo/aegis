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
from .artifact import runtime_base
from .artifact_paths import ARTIFACT_RELPATHS
from .runtime_paths import RUNS_ROOT, is_runtime_output
from .static_assertions import TEST_SCRIPT_PATH, verified_expectations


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
                        r"AuthenticationManager|@PermitAll|"
                        r"\b(password|secret)\s*[=:]|\btoken\s*=)", re.I)
_SECURITY_DISABLE = re.compile(r"(permitAll|csrf\(\)\.disable|security\.enabled\s*[:=]\s*false|"
                               r"@PermitAll|disableSecurity|cors\(\)\.disable)", re.I)
_CONTRACT_PATH = re.compile(r"(/api/|/dto/|controller|contract|/event/|\.proto|openapi|swagger|"
                            r"/feign/|/rpc/|resources?/.*\.ya?ml)", re.I)
_CONTRACT_DIFF = re.compile(r"(@RequestMapping|@GetMapping|@PostMapping|@PutMapping|@DeleteMapping|"
                            r"\binterface\s+\w+|@PathVariable|@RequestParam|@RequestBody|@PatchMapping|message\s+\w+\s*\{|"
                            r"\brpc\s+\w+|service\s+\w+\s*\{)", re.I)
_DEP_MANIFEST = re.compile(r"(pom\.xml|package\.json|build\.gradle|go\.mod|requirements\.txt|"
                           r"Cargo\.toml|build\.gradle\.kts|pyproject\.toml)$", re.I)
_DEP_DIFF = re.compile(r"(<version>|\"version\"|implementation\s|api\s|dependency|"
                       r"require\(|^\s*[\w.-]+\s*=\s*\"?\d)", re.I | re.M)
_SENSITIVE = re.compile(r"(pii|personal_data|id_card|idcard|bank_account|salary|medical|gdpr|"
                        r"confidential|regulated|encrypt)", re.I)
_PRIVILEGE = re.compile(r"\b(GRANT\s+[^\n]+\s+TO|REVOKE\s+[^\n]+\s+FROM|"
                        r"(?:CREATE|ALTER)\s+ROLE|SUPERUSER|chmod\s+777|root\s*privilege)\b", re.I)
_IRREVERSIBLE = re.compile(r"(rm\s+-rf|DROP\s+DATABASE|deploy\s+--prod|production\s+release|"
                           r"publish\s+-- irreversible|force\s+push|git\s+push\s+--force)", re.I)
_DOC_PATH = re.compile(r"\.(?:md|markdown|rst|adoc|txt)$", re.I)
_CONTROLLER_PATH = re.compile(r"controller.*\.java$", re.I)
_PUBLIC_METHOD = re.compile(r"(?m)^\s*public\s+(?:[\w<>.,?\[\] ]+\s+)?\w+\s*\(")


_HUNK_RANGE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
AssertionLines = Dict[Tuple[str, str], Dict[int, Tuple[str, str]]]


def _changed_content(diff: str, verified: Optional[AssertionLines] = None) -> Tuple[str, str, str, set]:
    """Return changed lines, added lines, proof-filtered lines and paths."""
    if not any(line.startswith("diff --git ") for line in diff.splitlines()):
        return diff, diff, diff, set()
    changes = []
    added = []
    assertion_aware = []
    observed_paths = set()
    in_hunk = False
    paths = {"-": "", "+": ""}
    positions: Dict[str, int] = {}
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            paths = {"-": "", "+": ""}
        elif not in_hunk and line.startswith(("--- ", "+++ ")):
            name = line[4:].split("\t", 1)[0].strip('"')
            if name != "/dev/null":
                paths[line[0]] = name[2:] if name.startswith(("a/", "b/")) else name
        elif line.startswith("@@ "):
            in_hunk = True
            observed_paths.update(path for path in paths.values() if path)
            match = _HUNK_RANGE.match(line)
            positions = {"-": int(match[1]), "+": int(match[2])} if match else {}
        elif in_hunk and line.startswith(" "):
            for side in positions:
                positions[side] += 1
        elif in_hunk and line.startswith(("+", "-")):
            side, content = line[0], line[1:]
            number = positions.get(side, 0)
            if side in positions:
                positions[side] += 1
            path = paths[side]
            if (_DOC_PATH.search(path) or path in ARTIFACT_RELPATHS.values()
                    or path.startswith((".aegis/state/", ".aegis/evidence/"))):
                continue
            if not content.lstrip().startswith(("//", "/*", "*", "<!--")):
                changes.append(content)
                entry = (verified or {}).get((side, path), {}).get(number)
                assertion_aware.append(entry[1] if entry and entry[0] == content else content)
                if side == "+":
                    added.append(content)
    return "\n".join(changes), "\n".join(added), "\n".join(assertion_aware), observed_paths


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
                         modules: Optional[Iterable[Any]] = None, *,
                         diff_parts: Optional[Iterable[str]] = None,
                         verified_local_assertions: Optional[Tuple[str, AssertionLines]] = None,
                         ) -> Dict[str, Any]:
    """Derive hard triggers from change evidence (R1-A).

    Returns {triggers, uncertain, evidence}. ``uncertain`` is True when the
    change scope cannot be reliably determined (no files and no diff), which
    assess_risk turns into a safer HIGH floor for consequential actions.
    """
    files = [str(f).replace("\\", "/") for f in (changed_files or [])]
    raw_diff = diff_text or ""
    trusted_diff, assertion_lines = verified_local_assertions or ("", {})
    parts = [_changed_content(part, assertion_lines if part == trusted_diff else None)
             for part in (diff_parts if diff_parts is not None else [raw_diff])]
    diff = "\n".join(content for content, _, _, _ in parts)
    added_diff = "\n".join(added for _, added, _, _ in parts)
    assertion_aware_diff = "\n".join(content for _, _, content, _ in parts)
    observed_paths = set().union(*(paths for _, _, _, paths in parts))
    code_files = [f for f in files if not _DOC_PATH.search(f)]
    triggers: List[str] = []
    evidence: List[str] = []

    def hit(trigger: str, why: str):
        if trigger not in triggers:
            triggers.append(trigger)
        evidence.append(why)

    sql_files = [f for f in code_files if f.lower().endswith(".sql")]
    if sql_files or _SQL_DDL.search(assertion_aware_diff) or _SQL_DML.search(assertion_aware_diff):
        hit("data_integrity_or_transaction_invariant", "DDL/DML change detected")
    # Destructive SQL is graded on ADDED lines only: a removed legacy DROP/DELETE
    # makes the change safer — flagging the deleted line mis-graded a mapper
    # statement rename into a forced CRITICAL (R1-A false positive).
    if _SQL_DESTRUCTIVE.search(added_diff) or any(_SQL_DESTRUCTIVE.search(f) for f in sql_files):
        hit("destructive_production_data_change", "destructive SQL (DROP/TRUNCATE/DELETE)")
    if any(_MIGRATION_PATH.search(f) for f in code_files):
        hit("data_integrity_or_transaction_invariant", "migration/schema file changed")

    if any(_AUTH_PATH.search(f) for f in code_files) or _AUTH_DIFF.search(assertion_aware_diff):
        hit("authentication_or_authorization_semantics", "auth/security surface changed")
    if _SECURITY_DISABLE.search(diff):
        hit("disabling_security_control", "security control disabled")
    if _PRIVILEGE.search(diff):
        hit("broad_live_privilege_change", "broad privilege/role change")

    contract_paths = [f for f in code_files if _CONTRACT_PATH.search(f)]
    if (_CONTRACT_DIFF.search(assertion_aware_diff)
            or any(not _CONTROLLER_PATH.search(f) or f not in observed_paths for f in contract_paths)
            or (contract_paths and _PUBLIC_METHOD.search(diff))):
        hit("public_contract_breaking_change", "API/DTO/event contract surface changed")

    if any(_DEP_MANIFEST.search(f) for f in files) and _DEP_DIFF.search(diff):
        hit("major_runtime_or_dependency_upgrade", "dependency manifest version change")

    if _SENSITIVE.search(diff) or any(_SENSITIVE.search(f) for f in code_files):
        hit("sensitive_data_processing_change", "sensitive/regulated data surface")

    if _IRREVERSIBLE.search(diff):
        hit("irreversible_production_action", "irreversible/production action marker")

    touched_modules = {m for m in (_module_of(f, modules) for f in code_files) if m}
    if len(touched_modules) > 1:
        hit("cross_module_boundary_change",
            f"change spans modules: {', '.join(sorted(touched_modules))}")

    uncertain = changed_files is None and not raw_diff.strip()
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


def _input_status(output: str, run_prefixes: tuple[str, ...]) -> Dict[str, str]:
    """Compare the same Git inputs on both sides of the snapshot.

    --no-renames -z -uall gives one XY/path per entry. A concurrent scan can
    create untracked records at any time, even after this scan's checks finish.
    Keep tracked changes, source files and governance inputs in the drift guard.
    """
    records = {}
    for line in output.split("\0"):
        if len(line) > 3:
            xy, path = line[:2], line[3:]
            if xy == "??" and path.startswith(run_prefixes):
                continue
            records[path] = xy
    return records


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


def _local_static_test_assertions(
        git: Any, head: str, manifest: List[Dict[str, Any]]
) -> AssertionLines:
    """Verify original and staged harnesses; bind proof to the staged bytes."""
    verified: AssertionLines = {}
    for entry in manifest:
        path = entry["path"]
        if entry["status"] != "staged" or not TEST_SCRIPT_PATH.search(path):
            continue
        old_rc, old = git("show", f"{head}:{path}")
        new_rc, new = git("show", f":{path}")
        if old_rc or new_rc or hashlib.sha256(new.encode("utf-8")).hexdigest() != entry["sha256"]:
            continue
        before = verified_expectations(old, removed=True)
        after = verified_expectations(new, removed=False)
        if before is not None and after is not None:
            verified["-", path] = before
            verified["+", path] = after
    return verified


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
            p = subprocess.run(["git", "-c", "core.quotePath=false", "-C", str(root), *args],
                               capture_output=True, encoding="utf-8", timeout=30)
            return p.returncode, p.stdout
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            return 1, ""

    rc, _ = git("rev-parse", "--is-inside-work-tree")
    if rc != 0:
        eff = sorted(f for f in (set(supplied or []) | set(pr_files))
                     if not _is_engine_output(f))
        prov = "no-trusted-baseline"
        if pr_present:
            prov = "trusted-pr+no-baseline" if pr_ok else "trusted-pr-invalid+no-baseline"
        return {"files": eff, "diff": (supplied_diff or "") + "\n" + pr_diff,
                "diff_parts": (pr_diff, supplied_diff or ""),
                "manifest": [], "uncertain": True, "provenance": prov, **pr_identity}

    run_prefixes = (RUNS_ROOT + "/",)
    runtime = runtime_base(root).resolve()
    resolved = root.resolve()
    if runtime != resolved and runtime.is_relative_to(resolved):
        run_prefixes += ((runtime.relative_to(resolved) / RUNS_ROOT).as_posix() + "/",)
    status_args = ("status", "--porcelain", "--no-renames", "-z", "-uall")
    rc2, status_out = git(*status_args)
    if rc2 != 0:
        # Git status failed: the change set cannot be trusted -> uncertain.
        eff = sorted(f for f in (set(supplied or []) | set(pr_files))
                     if not _is_engine_output(f))
        prov = "git-status-failed"
        if pr_present:
            prov = "trusted-pr+git-status-failed" if pr_ok else "trusted-pr-invalid+git-status-failed"
        return {"files": eff, "diff": (supplied_diff or "") + "\n" + pr_diff,
                "diff_parts": (pr_diff, supplied_diff or ""),
                "manifest": [], "uncertain": True, "provenance": prov, **pr_identity}
    status_map = _input_status(status_out, run_prefixes)
    diff_args = ("diff", "--no-ext-diff", "--no-textconv")
    _, head = git("rev-parse", "--verify", "HEAD")
    head = head.strip()
    rc3, diff_head = git(*diff_args, head or "HEAD")
    if rc3 != 0:
        if not head:  # Unborn branch: collect both layers separately.
            rc_work, work_diff = git(*diff_args)
            rc_index, index_diff = git(*diff_args, "--cached")
            rc3 = rc_work or rc_index
            diff_head = work_diff + "\n" + index_diff

    eff_files = sorted(f for f in (set(supplied or []) | set(status_map) | set(pr_files))
                       if not _is_engine_output(f))
    diff_parts = (pr_diff, supplied_diff or "", diff_head)
    eff_diff = "\n".join(diff_parts)
    manifest, unstable, unreadable = _snapshot_manifest(root, eff_files, status_map)
    assertion_lines = (
        _local_static_test_assertions(git, head, manifest)
        if head and not (rc3 or unstable or unreadable or pr_present) else {}
    )
    # TOCTOU guard: re-sample Git status and HEAD before using the source proof.
    rc2b, status_out_b = git(*status_args)
    _, head_after = git("rev-parse", "--verify", "HEAD")
    if rc2b != 0 or _input_status(status_out_b, run_prefixes) != status_map or head_after.strip() != head:
        unstable = True
    uncertain = unstable or unreadable or rc3 != 0
    provenance = "git+supplied" if not uncertain else "git+supplied(unstable)"
    if pr_present:
        # WP-01: an invalid/unverifiable trusted PR context can never be trusted.
        if not pr_ok:
            uncertain = True
        base_prov = "trusted-pr+git+supplied" if pr_ok else "trusted-pr-invalid+git+supplied"
        provenance = base_prov if not uncertain else base_prov + "(unstable)"
    return {"files": eff_files, "diff": eff_diff, "diff_parts": diff_parts, "manifest": manifest,
            "verified_local_assertions": (diff_head, assertion_lines) if not uncertain else None,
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
