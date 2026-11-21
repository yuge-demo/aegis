#!/usr/bin/env python3
"""
AEGIS v0.2 Phase 6-D — Development Trace Auto-Generator
Reads git diff, gate result, and test evidence to produce a structured trace entry.
"""

import os, sys, json, hashlib, subprocess
from datetime import datetime

ROOT = os.getcwd()
TRACES_DIR = f"{ROOT}/.aegis/traces"

def get_git_info():
    """Extract git state for trace."""
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()[:12]
    branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    changed = subprocess.run(["git", "diff", "--name-only", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip().split('\n')
    staged = subprocess.run(["git", "diff", "--cached", "--name-only"], capture_output=True, text=True, cwd=ROOT).stdout.strip().split('\n')
    all_changed = [f for f in set(changed + staged) if f]

    return {
        "sha": sha,
        "branch": branch,
        "changed_files": all_changed,
        "changed_count": len(all_changed),
    }


def load_latest_gate_result():
    """Find the most recent Phase 5 gate result."""
    state_dir = f"{ROOT}/.aegis/state/ci"
    if not os.path.isdir(state_dir):
        return None
    # Find newest phase5-*.json
    candidates = []
    for fname in os.listdir(state_dir):
        if fname.startswith("phase5-") and fname.endswith(".json"):
            candidates.append(os.path.join(state_dir, fname))
    if not candidates:
        return None
    latest = max(candidates, key=os.path.getmtime)
    with open(latest) as f:
        return json.load(f)


def generate_trace(git_info, gate_result, task_description="", risk_tier="LOW"):
    """Produce a development trace YAML entry."""
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    
    trace = {
        "task_id": f"AEGIS-TRACE-{timestamp}",
        "agent": "hermes",
        "timestamp": datetime.now().isoformat(),
        "git": {
            "sha": git_info["sha"],
            "branch": git_info["branch"],
            "changed_files": git_info["changed_files"],
        },
        "risk_tier": risk_tier,
        "gate": {
            "overall": gate_result.get("overall", "UNKNOWN") if gate_result else "NOT_RUN",
            "results": gate_result.get("results", {}) if gate_result else {},
        },
        "description": task_description,
        "status": "GENERATED",
    }

    # Write trace file
    os.makedirs(TRACES_DIR, exist_ok=True)
    trace_path = f"{TRACES_DIR}/{timestamp}-auto-trace.yaml"
    with open(trace_path, "w") as f:
        json.dump(trace, f, indent=2, ensure_ascii=False)

    return trace_path, trace


def generate_trace_report(trace, gate_result):
    """Print trace summary."""
    g = trace["git"]
    ga = trace["gate"]
    print(f"  Trace ID:  {trace['task_id']}")
    print(f"  Branch:    {g['branch']} @ {g['sha']}")
    print(f"  Files:     {len(g['changed_files'])} changed")
    for f in g['changed_files'][:5]:
        print(f"             {f}")
    if len(g['changed_files']) > 5:
        print(f"             ... and {len(g['changed_files'])-5} more")
    print(f"  Gate:      {ga['overall']}")
    for name, result in ga.get("results", {}).items():
        print(f"             {name}: {result.get('gate', '?')}")
    print(f"  Risk:      {trace['risk_tier']}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "generate"
    desc = sys.argv[2] if len(sys.argv) > 2 else "automated trace"

    git_info = get_git_info()
    gate_result = load_latest_gate_result()

    if cmd == "generate":
        trace_path, trace = generate_trace(git_info, gate_result, desc)
        generate_trace_report(trace, gate_result)
        print(f"\n  Trace saved: {trace_path}")
    elif cmd == "list":
        traces = sorted(os.listdir(TRACES_DIR))[-5:]
        for t in traces:
            print(f"  {t}")
    else:
        print("Usage: python3 trace-gen.py [generate|list] [description]")