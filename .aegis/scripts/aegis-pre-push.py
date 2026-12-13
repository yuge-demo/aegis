#!/usr/bin/env python3
"""Shared local Git hook. Check the commits in Git's pre-push protocol."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
PROJECT_CONFIG = Path(".aegis/aegis-project.yaml")
DEPENDENCY_MANIFESTS = ("package.json", "package-lock.json", "npm-shrinkwrap.json",
                        "pnpm-lock.yaml", "yarn.lock")


def git(root, *args, input_data=None):
    return subprocess.run(
        ["git", "-C", str(root), *args], input=input_data, check=True, timeout=60,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout


def push_updates(lines):
    for line in lines:
        local_ref, local_sha, remote_ref, remote_sha = line.split()
        if not all(len(sha) in (40, 64) and set(sha) <= set("0123456789abcdef")
                   for sha in (local_sha, remote_sha)):
            raise ValueError("Git supplied an invalid pre-push object ID")
        if local_sha.strip("0") and local_sha != remote_sha:
            yield local_ref, local_sha, remote_ref, remote_sha


def push_base(root, remote, remote_sha, commit):
    """Use the remote's advertised old tip or the known upstream history."""
    if remote_sha.strip("0"):
        return git(root, "rev-parse", "--verify", f"{remote_sha}^{{commit}}").decode().strip()
    upstreams = git(root, "for-each-ref", "--format=%(objectname)",
                    f"refs/remotes/{remote}/").decode().splitlines()
    if upstreams:
        try:
            return git(root, "merge-base", commit, *upstreams).decode().strip()
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 1:
                raise
    return git(root, "mktree", input_data=b"").decode().strip()


def governance_core(root):
    from core.install.lock import read_lock

    lock = read_lock(root)
    if lock is None:
        return CORE
    home = lock.get("aegis_home")
    if not isinstance(home, str):
        raise ValueError("Project version lock is missing aegis_home")
    core = Path(home)
    if not core.is_absolute() or not (core / "scripts/aegis.py").is_file():
        raise ValueError("Project version lock does not point to an AEGIS installation")
    return core


def reuse_node_dependencies(root, checkout):
    """Reuse locally installed dependencies when the package inputs are identical."""
    manifests = git(checkout, "ls-files", "-z", "--", "package.json", ":(glob)**/package.json")
    for name in manifests.split(b"\0"):
        if not name:
            continue
        directory = Path(os.fsdecode(name)).parent
        local = root / directory
        isolated = checkout / directory
        installed = local / "node_modules"
        if not installed.is_dir() or os.path.lexists(isolated / "node_modules"):
            continue
        for filename in DEPENDENCY_MANIFESTS:
            old, new = local / filename, isolated / filename
            if old.is_file() != new.is_file() or (old.is_file() and old.read_bytes() != new.read_bytes()):
                break
        else:
            (isolated / "node_modules").symlink_to(installed, target_is_directory=True)


@contextmanager
def source_checkout(root, commit):
    status = git(root, "status", "--porcelain=v1", "--untracked-files=no")
    untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z",
                    "--", ".", ":(exclude).aegis")
    if not status and not untracked and git(root, "rev-parse", "HEAD").decode().strip() == commit:
        yield root
        return

    with tempfile.TemporaryDirectory(prefix="aegis-pre-push-") as temporary:
        checkout = Path(temporary).resolve() / "source"
        git(root, "clone", "--shared", "--no-checkout", "--", str(root), str(checkout))
        git(checkout, "-c", "core.hooksPath=/dev/null", "checkout", "--detach", commit)
        if not (checkout / PROJECT_CONFIG).is_file():
            shutil.copytree(root / ".aegis", checkout / ".aegis", symlinks=True,
                            dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("state", "evidence", "__pycache__"))
        reuse_node_dependencies(root, checkout)
        yield checkout


def write_report(directory, report):
    (directory / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


def add_local_tool_paths():
    # Git invoked from an IDE may omit the user's package-manager paths.
    paths = os.environ.get("PATH", os.defpath).split(os.pathsep)
    for path in (Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if path.is_dir() and str(path) not in paths:
            paths.append(str(path))
    os.environ["PATH"] = os.pathsep.join(paths)


def build_environment(config):
    environment = dict(os.environ)
    java = config.technology.get("java", {})
    version = java.get("version", "")
    if java.get("enabled") and version.isdecimal():
        for prefix in (Path("/opt/homebrew/opt"), Path("/usr/local/opt")):
            home = prefix / f"openjdk@{version}"
            if os.access(home / "bin/java", os.X_OK):
                environment["JAVA_HOME"] = str(home)
                break
    return environment


def run_step(directory, name, argv, cwd, timeout, env=None):
    start = time.monotonic()
    log = directory / f"{name}.log"
    with log.open("wb") as output:
        try:
            with subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL,
                                  stdout=output, stderr=subprocess.STDOUT, env=env,
                                  start_new_session=os.name == "posix") as process:
                try:
                    code = process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    try:
                        if os.name == "posix":
                            os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
                    except ProcessLookupError:
                        pass  # The process already exited.
                    process.wait()
                    output.write(f"{name} timed out after {timeout} seconds\n".encode())
                    code = 3
        except OSError as exc:
            output.write(f"{type(exc).__name__}: could not start {name}\n".encode())
            code = 3
    print(f"AEGIS pre-push: {name} exit {code}. Log: {log}", file=sys.stderr)
    return {"id": name, "exit_code": code, "elapsed_seconds": round(time.monotonic() - start, 3),
            "log": log.name}


def check_update(root, remote, update, core, load_config):
    from core.engine.runtime_paths import CI_STATE_ROOT, runtime_dir

    local_ref, local_sha, remote_ref, remote_sha = update
    commit = git(root, "rev-parse", "--verify", f"{local_sha}^{{commit}}").decode().strip()
    base = push_base(root, remote, remote_sha, commit)
    state = runtime_dir(root, CI_STATE_ROOT).resolve()
    if not state.is_relative_to(root):
        raise ValueError("CI report directory leaves the project root")
    state.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f"pre-push-{commit[:10]}-", dir=state))
    files = directory / "changed-files.txt"
    diff = directory / "change.diff"
    steps = []
    report = {"local_ref": local_ref, "remote_ref": remote_ref, "commit": commit,
              "base": base, "governance_core": str(core) if core else None, "steps": steps}
    try:
        options = ("--no-ext-diff", "--no-textconv")
        files.write_bytes(git(root, "diff", *options, "--no-renames", "--name-only", "-z", base, commit))
        diff.write_bytes(git(root, "diff", *options, "--binary", "--find-renames", base, commit))
        with source_checkout(root, commit) as checkout:
            config_path = checkout / PROJECT_CONFIG
            config = load_config(config_path)
            if config.project_root != checkout:
                raise ValueError("Project root must match the source checked by the hook")
            if not config.commands:
                raise ValueError("Project build.commands is empty")
            if core:
                gate = run_step(
                    directory, "governance", [sys.executable, str(core / "scripts/aegis.py"),
                                              "run", "--mode", "full", "--config", str(config_path),
                                              "--changed-files", str(files), "--diff-file", str(diff),
                                              "--json"],
                    checkout, 900,
                )
            else:
                (directory / "governance.log").write_text(
                    "Governance installation unavailable; project CI still runs.\n", encoding="utf-8")
                gate = {"id": "governance", "exit_code": 3, "elapsed_seconds": 0,
                        "log": "governance.log"}
            steps.append(gate)
            # The local push gate reports governance separately. It does not
            # claim approval or make risk classifications a substitute for CI.
            try:
                evidence = json.loads((directory / "governance.log").read_text(encoding="utf-8"))
                outcome = evidence.get("overall") if isinstance(evidence, dict) else None
                gate["overall"] = outcome if outcome in ("PASS", "REVIEW", "SKIPPED", "FAIL", "BLOCKED") else "UNKNOWN"
            except (OSError, ValueError):
                gate["overall"] = "UNKNOWN"
            gate["advisory"] = True
            if gate["exit_code"] != 0 or gate["overall"] in ("FAIL", "BLOCKED", "UNKNOWN"):
                print("AEGIS pre-push: governance result is advisory; running project CI", file=sys.stderr)
            env = build_environment(config)
            ci_exit = 0
            for command in config.commands:
                cwd = command.working_dir.resolve()
                if not cwd.is_relative_to(checkout):
                    raise ValueError(f"Command {command.id} working directory leaves the checkout")
                step = run_step(directory, f"build-{command.id}", command.argv, cwd,
                                command.timeout_seconds, env)
                steps.append(step)
                if step["exit_code"] != 0 and ci_exit == 0:
                    ci_exit = step["exit_code"]
            if checkout == root and (
                git(checkout, "rev-parse", "HEAD").decode().strip() != commit
                or git(checkout, "status", "--porcelain=v1", "--untracked-files=no")
            ):
                raise ValueError("Checked-out files changed during pre-push CI")
        report["exit_code"] = ci_exit
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        report["exit_code"] = 3
        report["error"] = str(exc)
        raise
    finally:
        report.setdefault("exit_code", 3)
        write_report(directory, report)
        print(f"AEGIS pre-push: report {directory / 'report.json'}", file=sys.stderr)
    return report["exit_code"]


def main():
    root = Path.cwd().resolve()
    config_path = root / PROJECT_CONFIG
    if not config_path.is_file():
        return 0

    plan = sys.argv[1:] == ["--plan"]
    if not plan and len(sys.argv) != 3:
        print("Usage: aegis-pre-push.py --plan (otherwise invoked by Git)", file=sys.stderr)
        return 1
    try:
        updates = list(push_updates(sys.stdin)) if not plan else []
        if not plan and not updates:
            return 0
        if os.environ.get("AEGIS_SOURCE_ROOT") or os.environ.get("AEGIS_RUNTIME_ROOT"):
            raise ValueError("The local hook cannot run inside an isolated governance scan")

        for variable in git(root, "rev-parse", "--local-env-vars").decode().splitlines():
            os.environ.pop(variable, None)
        add_local_tool_paths()
        sys.path.insert(0, str(CORE))
        from core.errors import ConfigValidationError
        from core.loader import load_config_or_raise

        try:
            core = governance_core(root)
        except (OSError, ValueError) as exc:
            print(f"AEGIS pre-push: governance installation unavailable: {exc}", file=sys.stderr)
            core = None
        try:
            if plan:
                config = load_config_or_raise(config_path)
                print(json.dumps({"project": config.project_id, "governance_core": str(core) if core else None,
                                  "java_home": build_environment(config).get("JAVA_HOME"),
                                  "build_commands": [cmd.id for cmd in config.commands]},
                                 ensure_ascii=False))
                return 0
            for update in updates:
                code = check_update(root, sys.argv[1], update, core, load_config_or_raise)
                if code != 0:
                    return code
        except ConfigValidationError as exc:
            print(f"AEGIS pre-push: invalid project configuration: {exc}", file=sys.stderr)
            return 3
    except (ImportError, KeyError, OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"AEGIS pre-push: BLOCKED: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
