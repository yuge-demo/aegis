#!/usr/bin/env python3
"""
AEGIS v0.2 Phase 3-A — Test Asset Governance Checker
Observe mode. Builds reverse index of tests → assets, detects deletions, missing fixtures.

Capabilities:
- File reference reverse index (test → SQL → DDL → seed data)
- Deletion impact analysis (which tests break if file is deleted)
- Missing fixture detection (referenced files that don't exist)
- DDL ↔ table ownership mapping
- Seed data uniqueness check (idempotent INSERT patterns)
"""

import os, re, sys, json
from collections import defaultdict
from pathlib import Path

ROOT = os.getcwd()
TEST_ROOT = f"{ROOT}/RuoYi-Vue/ruoyi-system/src/test"
SQL_ROOT = f"{ROOT}/RuoYi-Vue/sql"
MAPPER_ROOT = f"{ROOT}/RuoYi-Vue/ruoyi-system/src/main/resources/mapper"

# ---- 1. Scan test files for SQL/asset references ----

def scan_test_file(filepath):
    """Extract file path references from a test Java file."""
    refs = []
    with open(filepath) as f:
        content = f.read()

    # Pattern: literal file paths in strings
    # "sql/xxx.sql", "resources/xxx.json", "RuoYi-Vue/sql/xxx"
    for m in re.finditer(r'["\'](?:sql/[\w./_-]+\.sql|[\w/_-]*\.sql|[\w/_-]*\.json|[\w/_-]*\.csv|[\w/_-]*\.yaml)["\']', content):
        refs.append(("LITERAL", m.group(0).strip("'\"")))

    # Pattern: Files.newDirectoryStream(sqlDir(), "*.sql")
    if re.search(r'sqlDir\(\)|Files\.list\(sqlDir\(\)|newDirectoryStream\(sqlDir', content):
        refs.append(("WILDCARD", "sql/*.sql"))

    # Pattern: readModuleFile("sql/xxx.sql")
    for m in re.finditer(r'readModuleFile\s*\(\s*"([^"]+)"', content):
        refs.append(("MODULE_FILE", m.group(1)))

    return refs


def scan_sql_file(filepath):
    """Extract table names and DDL statements from a SQL file."""
    with open(filepath) as f:
        content = f.read()

    tables = set()
    # CREATE TABLE / ALTER TABLE
    for m in re.finditer(r'(?:CREATE|ALTER)\s+(?:TABLE|VIEW)\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', content, re.IGNORECASE):
        tables.add(m.group(1).lower())

    # Procedural checks
    has_sp_guard = 'CREATE PROCEDURE' in content or 'DELIMITER' in content
    has_insert_ignore = 'INSERT IGNORE' in content
    has_on_duplicate = 'ON DUPLICATE KEY' in content
    has_replace = 'REPLACE INTO' in content
    has_signal = 'SIGNAL' in content

    return {
        "file": filepath,
        "tables": list(tables),
        "has_sp_guard": has_sp_guard,
        "has_insert_ignore": has_insert_ignore,
        "has_on_duplicate": has_on_duplicate,
        "has_replace": has_replace,
        "has_signal": has_signal,
    }


# ---- 2. Build reverse index ----

def build_reverse_index():
    """Build {asset_path: [consuming_test_files]} index."""
    index = defaultdict(list)

    # Scan test files
    for root_dir, dirs, files in os.walk(TEST_ROOT):
        for fname in files:
            if not fname.endswith(".java"):
                continue
            fpath = os.path.join(root_dir, fname)
            refs = scan_test_file(fpath)
            test_rel = fpath.replace(TEST_ROOT + "/", "")
            for ref_type, ref_path in refs:
                if ref_type == "WILDCARD":
                    # Track which tests scan the entire sql/ directory
                    index["WILDCARD:sql/*.sql"].append(test_rel)
                else:
                    # Resolve relative path to absolute
                    if ref_path.startswith("sql/"):
                        abs_ref = os.path.join(SQL_ROOT, os.path.basename(ref_path))
                        resolved = ref_path  # keep as relative
                    elif ref_path.startswith("RuoYi-Vue/sql/"):
                        resolved = ref_path.replace("RuoYi-Vue/sql/", "sql/")
                    else:
                        resolved = ref_path
                    index[resolved].append(test_rel)

    return index


def build_ddl_ownership():
    """Build {table_name: [creating_sql_files]} ownership index."""
    ownership = defaultdict(list)
    for fname in sorted(os.listdir(SQL_ROOT)):
        if not fname.endswith(".sql"):
            continue
        fpath = os.path.join(SQL_ROOT, fname)
        info = scan_sql_file(fpath)
        for table in info["tables"]:
            ownership[table].append({
                "file": f"sql/{fname}",
                "has_sp_guard": info["has_sp_guard"],
                "has_insert_ignore": info["has_insert_ignore"],
                "has_signal": info["has_signal"],
            })
    return ownership


# ---- 3. Detection functions ----

def check_deletion_impact(index, deleted_path):
    """Which tests would break if this file is deleted?"""
    key = deleted_path
    # Also try sql/ prefix
    if not deleted_path.startswith("sql/") and deleted_path.endswith(".sql"):
        key = f"sql/{os.path.basename(deleted_path)}"

    consumers = index.get(key, [])
    if not consumers:
        # Try matching by basename
        basename = os.path.basename(deleted_path)
        for k, v in index.items():
            if k.endswith(basename):
                consumers.extend(v)

    return list(set(consumers))


def check_missing_fixtures(index):
    """Find test references to files that don't exist."""
    missing = []
    for ref_path, consumers in index.items():
        if ref_path.startswith("WILDCARD:"):
            continue
        # Resolve to absolute
        if ref_path.startswith("sql/"):
            abs_path = os.path.join(SQL_ROOT, os.path.basename(ref_path))
        else:
            abs_path = os.path.join(ROOT, ref_path)
        if not os.path.exists(abs_path):
            missing.append({
                "referenced_path": ref_path,
                "consumers": consumers,
                "status": "MISSING",
            })
    return missing


def check_seed_uniqueness(ddl_ownership):
    """Check seed data (INSERT statements) for idempotency protections."""
    findings = []
    for fname in sorted(os.listdir(SQL_ROOT)):
        if not fname.endswith(".sql"):
            continue
        fpath = os.path.join(SQL_ROOT, fname)
        with open(fpath) as f:
            content = f.read()

        # Count INSERT vs INSERT IGNORE / REPLACE INTO / ON DUPLICATE KEY
        raw_inserts = len(re.findall(r'INSERT\s+INTO\s+(\w+)', content))
        safe_inserts = len(re.findall(r'INSERT\s+IGNORE\s+INTO\s+(\w+)', content))
        dup_inserts = len(re.findall(r'ON\s+DUPLICATE\s+KEY', content))

        if raw_inserts > 0 and safe_inserts == 0 and dup_inserts == 0:
            raw_tables = re.findall(r'INSERT\s+INTO\s+(\w+)', content)
            findings.append({
                "file": f"sql/{fname}",
                "issue": "NO_IDEMPOTENCY",
                "tables": list(set(raw_tables)),
                "insert_count": raw_inserts,
                "detail": "Raw INSERT found without INSERT IGNORE or ON DUPLICATE KEY. Re-execution may fail on unique constraint.",
            })

    return findings


def check_ddl_idempotency(ddl_ownership):
    """Check DDL scripts for idempotency protection (SP + type guard + SIGNAL)."""
    findings = []
    for fname in sorted(os.listdir(SQL_ROOT)):
        if not fname.endswith(".sql"):
            continue
        fpath = os.path.join(SQL_ROOT, fname)
        info = scan_sql_file(fpath)
        if info["tables"] and not info["has_sp_guard"]:
            findings.append({
                "file": f"sql/{fname}",
                "issue": "NO_SP_GUARD",
                "tables": info["tables"],
                "detail": "DDL has CREATE/ALTER but no SP guard (CREATE PROCEDURE/DELIMITER) for idempotency.",
            })

    return findings


# ---- 4. Test Matrix ----

def print_section(title):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


def test_matrix():
    """Run all 7 test scenarios."""
    print_section("AEGIS P3-A — Test Asset Governance Scan")
    print(f"  Code root: {ROOT}")
    print(f"  Test files: {sum(1 for _ in Path(TEST_ROOT).rglob('*.java'))}")
    print(f"  SQL files:  {len(os.listdir(SQL_ROOT))}")

    # Build data
    index = build_reverse_index()
    ddl_ownership = build_ddl_ownership()

    # Test 1: Delete a SQL file referenced by tests
    print_section("Test 1: Delete referenced SQL → detect consumers")
    # Find a SQL file that's referenced
    referenced = {k: v for k, v in index.items() if not k.startswith("WILDCARD:")}
    if referenced:
        example_key = list(referenced.keys())[0]
        consumers = check_deletion_impact(index, example_key)
        status = "PASS" if consumers else "FAIL"
        print(f"  [{status}] Deleting {example_key}")
        print(f"         Consumers ({len(consumers)}): {', '.join(consumers[:3])}")
        if len(consumers) > 3:
            print(f"         ...and {len(consumers)-3} more")
    else:
        print(f"  [SKIP] No direct SQL references found in test files")

    # Test 2: Delete a file with no references → no false positive
    print_section("Test 2: Delete unreferenced file → no false positive")
    # Find a SQL file that's NOT referenced
    all_sql = set(os.listdir(SQL_ROOT))
    ref_basenames = set()
    for k in index:
        if k.endswith(".sql"): 
            ref_basenames.add(os.path.basename(k))
    unreferenced = all_sql - ref_basenames
    if unreferenced:
        example = f"sql/{list(unreferenced)[0]}"
        consumers = check_deletion_impact(index, example)
        status = "PASS" if not consumers else "FAIL (false positive)"
        print(f"  [{status}] Deleting {example}")
        print(f"         Consumers: {len(consumers)} (expected 0)")
    else:
        print(f"  [SKIP] No unreferenced SQL files — all 36 are referenced by tests")

    # Test 3: Delete fixture referenced by multiple tests
    print_section("Test 3: Multi-consumer deletion → list all")
    multi = {k: v for k, v in referenced.items() if len(v) >= 2}
    if multi:
        example_key = sorted(multi.keys(), key=lambda x: -len(multi[x]))[0]
        consumers = check_deletion_impact(index, example_key)
        print(f"  [PASS] {example_key} consumed by {len(consumers)} tests:")
        for c in consumers[:5]:
            print(f"         - {c}")
    else:
        print(f"  [INFO] No multi-consumer SQL references found")

    # Test 4: Delete DDL authority file → show rebuild impact
    print_section("Test 4: Delete DDL file → show table rebuild impact")
    ddl_files = [f for f in os.listdir(SQL_ROOT) if f.endswith(".sql")]
    # Pick a file that creates tables
    for fname in ddl_files:
        tables = scan_sql_file(os.path.join(SQL_ROOT, fname))["tables"]
        if tables:
            print(f"  sql/{fname} creates tables: {', '.join(tables[:5])}")
            consumers = check_deletion_impact(index, f"sql/{fname}")
            if consumers:
                print(f"         Also consumed by {len(consumers)} tests")
            break

    # Test 5: Modify seed data → check uniqueness
    print_section("Test 5: Seed data idempotency check")
    seed_issues = check_seed_uniqueness(ddl_ownership)
    if seed_issues:
        for issue in seed_issues:
            print(f"  [WARN] {issue['file']}: {issue['issue']} on {issue['tables']}")
            print(f"         {issue['detail']}")
    else:
        print(f"  [PASS] All seed INSERTs use INSERT IGNORE or ON DUPLICATE KEY")

    # Test 6: Historical missing assets → EXISTING
    print_section("Test 6: Missing fixture detection (EXISTING)")
    missing = check_missing_fixtures(index)
    if missing:
        for m in missing:
            print(f"  [EXISTING] {m['referenced_path']} referenced by {len(m['consumers'])} tests but file missing")
            for c in m['consumers'][:3]:
                print(f"            - {c}")
    else:
        print(f"  [PASS] All referenced files exist")

    # Test 7: New missing asset → NEW (simulated)
    print_section("Test 7: Simulated new missing asset")
    fake_ref = "sql/nonexistent_new_feature.sql"
    fake_consumers = ["test/FakeTest.java"]
    index[fake_ref] = fake_consumers
    missing_new = check_missing_fixtures(index)
    new_missing = [m for m in missing_new if m["referenced_path"] == fake_ref]
    # Clean up
    del index[fake_ref]
    if new_missing:
        print(f"  [PASS] Detected new missing: {new_missing[0]['referenced_path']}")
        print(f"         Status: {new_missing[0]['status']}")
    else:
        print(f"  [FAIL] New missing not detected")

    # DDL idempotency
    print_section("DDL Idempotency Summary")
    ddl_issues = check_ddl_idempotency(ddl_ownership)
    if ddl_issues:
        for issue in ddl_issues[:5]:
            print(f"  [WARN] {issue['file']}: NO_SP_GUARD — {', '.join(issue['tables'][:3])}")
    else:
        print(f"  [PASS] All DDL scripts have SP guards")

    # ---- Output JSON ----
    output = {
        "version": "0.3.0-draft",
        "mode": "observe",
        "summary": {
            "test_files_scanned": sum(1 for _ in Path(TEST_ROOT).rglob('*.java')),
            "sql_files_scanned": len(os.listdir(SQL_ROOT)),
            "references_found": len(index),
            "missing_fixtures": len(missing),
            "seed_issues": len(seed_issues),
            "ddl_no_guard": len(ddl_issues),
        },
        "reverse_index": {k: v for k, v in index.items() if not k.startswith("WILDCARD:")},
        "wildcard_consumers": index.get("WILDCARD:sql/*.sql", []),
        "ddl_ownership": {k: [entry["file"] for entry in v] for k, v in ddl_ownership.items()},
        "seed_uniqueness_issues": seed_issues,
        "ddl_idempotency_issues": ddl_issues,
        "missing_fixtures": missing,
    }

    json_path = f"{ROOT}/.aegis/assessments/architecture/p3a-scan.json"
    os.makedirs(os.path.dirname(json_path), exist_ok=True)
    with open(json_path, "w") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print_section("Output")
    print(f"  JSON: {json_path}")
    print(f"  References: {len(referenced)} direct + {len(index.get('WILDCARD:sql/*.sql', []))} wildcard tests")
    print(f"  Missing fixtures: {len(missing)}")
    print(f"  Seed issues: {len(seed_issues)}")
    print(f"  DDL without guard: {len(ddl_issues)}")

    return output


if __name__ == "__main__":
    test_matrix()