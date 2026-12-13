"""WP-01 — Trusted Change Evidence Provider (UNIFIED TRUST & EVIDENCE CLOSURE).

The unified engine must ground risk in a TRUSTED change set, not an agent-declared
one. This provider is the single explicit boundary that turns a trusted runner's
PR identity into authoritative Git change evidence:

  * PR identity (repository_id / repository / workflow_run_id / run_attempt /
    pr_number / base_sha / head_sha / trusted_core_sha) comes ONLY from the
    trusted runner's environment injection — NEVER from an agent-submitted JSON
    artifact or the untrusted PR yaml (same trust pattern as AEGIS_SOURCE_ROOT).
  * base/head commits are verified to EXIST in the trusted Git repo before use.
  * the diff is computed by the trusted side with external diff drivers and
    textconv disabled (``--no-ext-diff --no-textconv``), so a PR-controlled
    ``.git/config`` diff driver can never execute.
  * the trusted base..head change set is the AUTHORITY; supplied changed-files /
    diff and the working tree are only a FLOOR unioned on top, so a forged empty
    diff can never shrink the reviewed scope.

Absent a trusted PR context (local single-root development) the provider returns
None and ``resolve_change_evidence`` keeps its historical working-tree behavior
unchanged. Nothing here executes PR code: Git reads commits/diff as data only.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .runtime_paths import is_runtime_output

_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")

# Env keys the TRUSTED runner injects (never the PR). The upstream workflow_run
# event + a trusted GitHub API lookup populate these; the engine only reads them.
PR_ENV_KEYS = {
    "repository_id": "AEGIS_REPOSITORY_ID",
    "repository": "AEGIS_REPOSITORY",
    "workflow_run_id": "AEGIS_WORKFLOW_RUN_ID",
    "run_attempt": "AEGIS_RUN_ATTEMPT",
    "pr_number": "AEGIS_PR_NUMBER",
    "base_sha": "AEGIS_PR_BASE_SHA",
    "head_sha": "AEGIS_PR_HEAD_SHA",
    "trusted_core_sha": "AEGIS_TRUSTED_CORE_SHA",
}


def _norm_sha(v: Any) -> str:
    return str(v or "").strip().lower()


def _git_env() -> Dict[str, str]:
    """Harden Git against a hostile repo config: no system/global config, no
    terminal prompt, no external diff/textconv/pager. The diff is data only."""
    env = dict(os.environ)
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_PAGER="cat", PAGER="cat")
    return env


def load_trusted_pr_context() -> Optional[Dict[str, str]]:
    """Read the trusted PR identity from runner-injected env. Returns None when
    no PR context is present (local single-root mode). A context is present when
    at least one of base/head SHA is injected; validation is separate so a
    partial/forged context is surfaced as invalid, not silently treated as local.
    """
    base = _norm_sha(os.environ.get(PR_ENV_KEYS["base_sha"]))
    head = _norm_sha(os.environ.get(PR_ENV_KEYS["head_sha"]))
    if not base and not head:
        return None
    ctx = {k: os.environ.get(env_key, "").strip() for k, env_key in PR_ENV_KEYS.items()}
    ctx["base_sha"] = base
    ctx["head_sha"] = head
    ctx["trusted_core_sha"] = _norm_sha(ctx["trusted_core_sha"])
    return ctx


def validate_pr_context(ctx: Optional[Dict[str, str]]) -> List[str]:
    """Cross-validate the trusted PR identity. Returns issue codes (empty=ok).
    A present-but-invalid context is fail-closed (never a trustworthy LOW)."""
    if not ctx:
        return ["PR_CONTEXT_MISSING"]
    issues: List[str] = []
    for field in ("base_sha", "head_sha"):
        if not _SHA_RE.match(ctx.get(field, "")):
            issues.append(f"PR_{field.upper()}_INVALID")
    if ctx.get("base_sha") and ctx.get("head_sha") and ctx["base_sha"] == ctx["head_sha"]:
        issues.append("PR_BASE_EQUALS_HEAD")
    if not str(ctx.get("pr_number", "")).isdigit():
        issues.append("PR_NUMBER_INVALID")
    if not str(ctx.get("repository_id", "")).isdigit():
        issues.append("REPOSITORY_ID_INVALID")
    if not ctx.get("repository"):
        issues.append("REPOSITORY_MISSING")
    if not str(ctx.get("workflow_run_id", "")).isdigit():
        issues.append("WORKFLOW_RUN_ID_INVALID")
    if not str(ctx.get("run_attempt", "")).isdigit():
        issues.append("RUN_ATTEMPT_INVALID")
    if ctx.get("trusted_core_sha") and not _SHA_RE.match(ctx["trusted_core_sha"]):
        issues.append("TRUSTED_CORE_SHA_INVALID")
    return issues


def _git(root: Path, *args: str, timeout: int = 30) -> Tuple[int, str]:
    try:
        p = subprocess.run(["git", "-C", str(root), *args],
                           capture_output=True, text=True, timeout=timeout,
                           env=_git_env())
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def verify_pr_commits(root: Any, base_sha: str, head_sha: str) -> List[str]:
    """Both base and head must exist as commits in the trusted repo. Returns
    issue codes (empty=ok). A missing commit means the claimed PR scope cannot be
    trusted -> fail-closed."""
    root = Path(root)
    issues: List[str] = []
    rc, _ = _git(root, "rev-parse", "--is-inside-work-tree")
    if rc != 0:
        return ["PR_REPO_NOT_GIT"]
    for label, sha in (("base", base_sha), ("head", head_sha)):
        rc, _ = _git(root, "cat-file", "-e", f"{sha}^{{commit}}")
        if rc != 0:
            issues.append(f"PR_{label.upper()}_COMMIT_MISSING")
    return issues


def trusted_pr_diff(root: Any, base_sha: str, head_sha: str
                    ) -> Tuple[str, List[str], bool]:
    """Trusted-side ``git diff --no-ext-diff --no-textconv --find-renames --binary
    base head``. Returns (diff_text, changed_files, ok). External diff drivers and
    textconv are disabled so no PR-controlled command runs. ok=False on any Git
    failure (the caller treats that as uncertain, never a trustworthy PASS)."""
    root = Path(root)
    rc, diff = _git(root, "-c", "core.quotePath=false", "diff", "--no-ext-diff", "--no-textconv",
                    "--find-renames", "--binary", base_sha, head_sha)
    if rc != 0:
        return "", [], False
    rc2, names = _git(root, "diff", "--no-ext-diff", "--no-textconv",
                      "--no-renames", "--name-only", "-z", base_sha, head_sha)
    if rc2 != 0:
        return diff, [], False
    files = sorted({name for name in names.split("\0") if name})
    return diff, files, True


def build_trusted_change_evidence(root: Any,
                                  ctx: Optional[Dict[str, str]] = None
                                  ) -> Dict[str, Any]:
    """Orchestrate the trusted change evidence: validate identity, verify commits,
    compute the trusted diff. Returns a dict consumed by resolve_change_evidence:
      {present, ok, issues, base_sha, head_sha, pr_number, repository_id,
       repository, workflow_run_id, run_attempt, trusted_core_sha, files, diff,
       provenance}
    present=False -> no PR context (local mode); ok=False -> fail-closed uncertain.
    """
    ctx = ctx if ctx is not None else load_trusted_pr_context()
    if ctx is None:
        return {"present": False, "ok": True, "issues": [], "files": [], "diff": "",
                "provenance": "local-no-pr"}
    issues = validate_pr_context(ctx)
    out: Dict[str, Any] = {
        "present": True, "ok": False, "issues": issues,
        "base_sha": ctx.get("base_sha", ""), "head_sha": ctx.get("head_sha", ""),
        "pr_number": ctx.get("pr_number", ""), "repository_id": ctx.get("repository_id", ""),
        "repository": ctx.get("repository", ""), "workflow_run_id": ctx.get("workflow_run_id", ""),
        "run_attempt": ctx.get("run_attempt", ""), "trusted_core_sha": ctx.get("trusted_core_sha", ""),
        "files": [], "diff": "", "provenance": "trusted-pr-invalid",
    }
    if issues:
        return out
    commit_issues = verify_pr_commits(root, ctx["base_sha"], ctx["head_sha"])
    if commit_issues:
        out["issues"] = commit_issues
        return out
    diff, files, ok = trusted_pr_diff(root, ctx["base_sha"], ctx["head_sha"])
    if not ok:
        out["issues"] = ["PR_DIFF_FAILED"]
        return out
    out.update(ok=True, files=files, diff=diff, provenance="trusted-pr")
    return out


def _worktree_entry(path: Path, tracked: bool) -> bytes:
    """Hash the actual file, independent of Git's stat cache. Never follow a link."""
    try:
        before = path.lstat()
    except FileNotFoundError:
        if tracked:  # tracked deletion, still present in the index
            return b"deleted"
        raise
    digest = hashlib.sha256()
    if stat.S_ISLNK(before.st_mode):
        digest.update(os.fsencode(os.readlink(path)))
    elif stat.S_ISREG(before.st_mode):
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    else:
        raise ValueError("unsupported working-tree entry")
    after = path.lstat()
    if (before.st_ino, before.st_size, before.st_mode, before.st_mtime_ns) != (
            after.st_ino, after.st_size, after.st_mode, after.st_mtime_ns):
        raise ValueError("unstable working-tree file")
    return str(before.st_mode).encode() + b":" + digest.digest()


def git_provenance(root: Path, runtime_root: Optional[Path] = None) -> tuple[str, str]:
    """Bind HEAD, index stages and actual bytes of Git-visible project inputs."""
    def git(*args: str) -> bytes:
        return subprocess.run(["git", "-C", str(root), *args], env=_git_env(), check=True,
                              capture_output=True, timeout=30).stdout

    try:
        root = root.resolve()
        commit = git("rev-parse", "--verify", "HEAD").strip()
        index = {}
        for row in git("ls-files", "--stage", "-z", "--", ".").split(b"\0"):
            if row:
                entry, name = row.split(b"\t", 1)
                if not entry.endswith(b" 0"):
                    raise ValueError("unmerged index")
                index[name] = entry
        others = git("ls-files", "--others", "--exclude-standard", "-z", "--", ".")
        names = set(index).union(filter(None, others.split(b"\0")))
        runtime = (runtime_root or root).resolve()
        digest = hashlib.sha256(b"aegis-worktree-v2\0" + commit + b"\0")
        checked = set()
        for name in sorted(names):
            rel = os.fsdecode(name)
            path = root / rel
            if is_runtime_output(rel) or (runtime != root and path.is_relative_to(runtime)
                                          and is_runtime_output(path.relative_to(runtime))):
                continue
            if path.parent not in checked:
                if not path.is_relative_to(root) or path.parent.resolve() != path.parent:
                    raise ValueError("redirected working-tree path")
                checked.add(path.parent)
            value = _worktree_entry(path, name in index)
            digest.update(name + b"\0" + index.get(name, b"untracked") + b"\0" + value + b"\0")
        return commit.decode("ascii"), digest.hexdigest()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        logging.getLogger(__name__).error("Cannot establish baseline Git provenance (%s)",
                                          type(exc).__name__)
        return "", ""
