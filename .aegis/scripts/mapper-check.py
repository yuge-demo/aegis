#!/usr/bin/env python3
"""
AEGIS v0.2 Phase 3-C — MyBatis XML Structural Parser + ARCH-003 Table Ownership Checker
Observe mode. XML-aware, not regex-only.

Three layers:
  L1: MyBatis XML parser (namespace, operations, includes)
  L2: SQL table extractor (SELECT/JOIN/INSERT/UPDATE/DELETE)
  L3: ARCH-003 ownership analysis (cross-module table R/W)

Dynamic SQL handling: <if>/<choose>/<foreach>/<trim>/<where>/<set> are resolved by
extracting static SQL portions while preserving table references. <include> fragments
are resolved by building a fragment map. Unresolvable constructs are flagged as UNKNOWN.
"""

import os, re, sys, json
from collections import defaultdict
from xml.etree import ElementTree as ET

ROOT = os.getcwd()
MAPPER_ROOT = f"{ROOT}/RuoYi-Vue/ruoyi-system/src/main/resources/mapper"

# ---- Module / Table Ownership (from Phase 2.1) ----
TABLE_OWNER = {
    "sys_contract": "contract", "sys_contract_item": "contract",
    "sys_contract_execution_stage": "contract", "sys_contract_execution_report": "contract",
    "sys_contract_execution_report_item": "contract",
    "sys_contract_reminder_rule": "contract", "sys_contract_delay": "contract",
    "sys_contract_inspection": "contract", "sys_contract_audit_log": "contract",
    "sys_contract_pending_payment": "contract", "sys_contract_payment_plan": "contract",
    "sys_contract_template": "contract", "sys_contract_template_stage": "contract",
    "sys_contract_notify_record": "contract",
    "st_purchase_order_head": "purchase", "st_purchase_order_item": "purchase",
    "st_arrival_accept_head": "purchase", "st_arrival_accept_item": "purchase",
    "st_final_accept_head": "purchase", "st_purchase_receipt_head": "purchase",
    "st_purchase_receipt_item": "purchase", "st_purchase_return_head": "purchase",
    "st_warranty_accept_head": "purchase",
    "deposit_account": "deposit", "deposit_txn": "deposit",
    "deposit_invoice_return": "deposit", "deposit_invoice_split": "deposit",
    "aa_asset_card": "asset", "aa_asset_location": "asset",
    "fa_asset_card": "fixedasset",
    "st_stock_item": "stock", "st_stock_transfer_in": "stock",
    "sys_budget": "budget", "sys_dict_data": "basic", "sys_dict_type": "basic",
    "sys_user": "basic", "sys_role": "basic", "sys_menu": "basic",
    "sys_config": "basic", "sys_dept": "basic",
}

def classify_module_from_namespace(namespace):
    """Map a MyBatis namespace to its business module."""
    for mod in ["contract", "purchase", "deposit", "asset", "stock", "budget", "basic"]:
        if f".mapper.{mod}." in namespace or namespace.endswith(f".{mod}"):
            return mod
    return "unknown"


def extract_tables_from_sql(sql_text):
    """Extract table names from SQL text using targeted regex."""
    tables = set()
    operations = []

    # Normalize whitespace
    sql = re.sub(r'\s+', ' ', sql_text).strip().lower()

    # INSERT INTO table
    for m in re.finditer(r'insert\s+into\s+(\w+)', sql):
        tables.add(m.group(1))
        operations.append(("WRITE", m.group(1), "INSERT"))

    # UPDATE table
    for m in re.finditer(r'update\s+(\w+)', sql):
        tables.add(m.group(1))
        operations.append(("WRITE", m.group(1), "UPDATE"))

    # DELETE FROM table
    for m in re.finditer(r'delete\s+from\s+(\w+)', sql):
        tables.add(m.group(1))
        operations.append(("WRITE", m.group(1), "DELETE"))

    # FROM table (SELECT)
    for m in re.finditer(r'from\s+(\w+)', sql):
        tbl = m.group(1)
        if tbl not in ('dual', 'where', 'select', 'ifnull', 'coalesce'):
            tables.add(tbl)
            operations.append(("READ", tbl, "SELECT/FROM"))

    # JOIN table
    for m in re.finditer(r'join\s+(\w+)', sql):
        tbl = m.group(1)
        if tbl not in ('on', 'using'):
            tables.add(tbl)
            operations.append(("READ", tbl, "JOIN"))

    # Subquery table references
    for m in re.finditer(r'\(\s*select\s+.*?from\s+(\w+)', sql):
        tables.add(m.group(1))
        operations.append(("READ", m.group(1), "SUBQUERY"))

    # Fallback: bare table names matching known schema (handles <choose>/<when> dynamic wrappers)
    # Match known table patterns: st_*, sys_*, deposit_*, aa_*, fa_*, bud_*
    for m in re.finditer(r'\b(st_\w+|sys_\w+|deposit_\w+|aa_\w+|fa_\w+|bud_\w+)\b', sql):
        tbl = m.group(1)
        if tbl not in tables and tbl in TABLE_OWNER:
            tables.add(tbl)
            operations.append(("READ", tbl, "BARENAME"))

    # Strip dynamic markers before returning
    return tables, operations


def resolve_includes(xml_tree, namespace):
    """Build a fragment map: refid → SQL text, then resolve <include> references."""
    fragments = {}
    for sql_elem in xml_tree.findall('.//sql[@id]'):
        fid = sql_elem.get('id')
        # Extract raw text including child elements
        fragments[fid] = extract_element_text(sql_elem)

    return fragments


def extract_element_text(elem):
    """Extract text from an element, including child element tags as markers."""
    parts = []
    if elem.text:
        parts.append(elem.text)
    for child in elem:
        tag = child.tag.lower()
        if tag in ('include',):
            # Leave include markers for resolution
            refid = child.get('refid', 'UNKNOWN')
            parts.append(f"/* include:{refid} */")
        elif tag in ('when', 'otherwise'):
            # Static sub-elements within dynamic containers: extract body directly
            inner = extract_element_text(child)
            parts.append(inner)
        elif tag in ('if', 'choose', 'foreach', 'trim', 'where', 'set'):
            # Dynamic tag: include its body text but strip XML tags
            inner = extract_element_text(child)
            if inner.strip():
                parts.append(f"/* dynamic:{tag} */ {inner}")
        else:
            inner = extract_element_text(child)
            if inner.strip():
                parts.append(inner)
    if elem.tail:
        parts.append(elem.tail)
    # Join with spaces to prevent word concatenation across elements
    return ' '.join(parts)


def resolve_sql_with_fragments(sql_text, fragments, depth=0):
    """Replace include markers with actual fragment SQL."""
    if depth > 5:
        return sql_text + " /* max-include-depth */"
    
    def replace_include(match):
        refid = match.group(1)
        if refid in fragments:
            return fragments[refid]
        return f" /* unresolved:{refid} */"
    
    return re.sub(r'/\*\s*include:(\S+)\s*\*/', replace_include, sql_text)


def parse_mapper_xml(filepath):
    """Parse a MyBatis Mapper XML file and extract table references."""
    try:
        tree = ET.parse(filepath)
        root = tree.getroot()
    except ET.ParseError as e:
        return {"file": filepath, "error": f"XML parse error: {e}", "status": "PARSE_ERROR"}

    namespace = root.get('namespace', 'unknown')
    module = classify_module_from_namespace(namespace)

    # Build fragment map
    fragments = resolve_includes(root, namespace)

    # Scan all operations
    operations = []
    unresolved_count = 0
    unknown_count = 0

    for tag in ['select', 'insert', 'update', 'delete']:
        for elem in root.findall(f'.//{tag}'):
            op_id = elem.get('id', 'unknown')
            raw_text = extract_element_text(elem)
            resolved = resolve_sql_with_fragments(raw_text, fragments)

            tables, table_ops = extract_tables_from_sql(resolved)

            # Classify each table reference
            for access_type, table_name, sql_verb in table_ops:
                owner = TABLE_OWNER.get(table_name)
                classification = "COMPLIANT"
                if owner and owner != module:
                    # basic module tables (sys_user, sys_dept, sys_dict_*) are shared platform
                    if owner == "basic" and access_type == "READ":
                        classification = "COMPLIANT"
                    elif access_type == "WRITE":
                        classification = "ARCH_003_VIOLATION"
                    else:
                        classification = "CROSS_MODULE_READ"

                operations.append({
                    "operation": f"{tag}#{op_id}",
                    "sql_verb": sql_verb,
                    "access_type": access_type,
                    "table": table_name,
                    "table_owner": owner or "unknown",
                    "mapper_module": module,
                    "classification": classification,
                    "has_dynamic_sql": 'dynamic' in resolved or 'include' in resolved,
                })

            # Count unresolved fragments
            if 'unresolved:' in resolved:
                unresolved_count += 1
            if any(kw in raw_text for kw in ('foreach', 'choose')):
                unknown_count += 1

    return {
        "file": filepath.replace(MAPPER_ROOT + "/", ""),
        "namespace": namespace,
        "module": module,
        "operations": operations,
        "unresolved_fragments": unresolved_count,
        "dynamic_unknown": unknown_count,
        "status": "PARSED",
    }


# ---- 14-Scenario Test Matrix ----

def build_test_xml(cases):
    """Build test Mapper XMLs for each scenario."""
    tests = {}
    for name, xml_content, expected in cases:
        fname = f"/tmp/aegis_p3c_test_{name}.xml"
        with open(fname, "w") as f:
            f.write(f'<mapper namespace="com.ruoyi.system.mapper.purchase.TestMapper">{xml_content}</mapper>')
        tests[name] = {"file": fname, "expected": expected}
    return tests


def test_fourteen_scenarios():
    """Run all 14 test scenarios."""
    print("\n" + "=" * 60)
    print("  P3-C Fourteen-Scenario Test Matrix")
    print("=" * 60)

    results = {}
    cases = [
        ("S1_simple_select",
         '<select id="findAll">SELECT * FROM st_purchase_order_head</select>',
         ["COMPLIANT:st_purchase_order_head"]),

        ("S2_multi_join",
         '<select id="findWithItems">SELECT h.*, i.material_name FROM st_purchase_order_head h JOIN st_purchase_order_item i ON h.order_id=i.order_id</select>',
         ["COMPLIANT:st_purchase_order_head", "COMPLIANT:st_purchase_order_item"]),

        ("S3_dynamic_if",
         '<select id="findByCondition">SELECT * FROM st_purchase_order_head WHERE 1=1 <if test="status != null">AND status=#{status}</if></select>',
         ["COMPLIANT:st_purchase_order_head"]),

        ("S4_choose_when",
         '<select id="findFlexible">SELECT * FROM <choose><when test="type==1">st_purchase_order_head</when><otherwise>st_arrival_accept_head</otherwise></choose></select>',
         ["COMPLIANT:st_purchase_order_head", "COMPLIANT:st_arrival_accept_head"]),

        ("S5_include_fragment",
         '<sql id="baseColumns">order_id, bill_no, status FROM st_purchase_order_head</sql><select id="findById"><include refid="baseColumns"/> WHERE order_id=#{id}</select>',
         ["COMPLIANT:st_purchase_order_head"]),

        ("S6_foreach",
         '<select id="findByIds">SELECT * FROM st_purchase_order_head WHERE order_id IN <foreach item="id" open="(" close=")" separator=",">#{id}</foreach></select>',
         ["COMPLIANT:st_purchase_order_head"]),

        ("S7_insert",
         '<insert id="save">INSERT INTO st_purchase_order_head(order_id, bill_no) VALUES(#{orderId}, #{billNo})</insert>',
         ["COMPLIANT:st_purchase_order_head"]),

        ("S8_update",
         '<update id="update">UPDATE st_purchase_order_head SET status=#{status} WHERE order_id=#{orderId}</update>',
         ["COMPLIANT:st_purchase_order_head"]),

        ("S9_delete",
         '<delete id="remove">DELETE FROM st_purchase_order_head WHERE order_id=#{orderId}</delete>',
         ["COMPLIANT:st_purchase_order_head"]),

        ("S10_subquery",
         '<select id="findWithContract">SELECT * FROM st_purchase_order_head WHERE contract_id IN (SELECT contract_id FROM sys_contract WHERE status=#{status})</select>',
         ["COMPLIANT:st_purchase_order_head", "CROSS_MODULE_READ:sys_contract"]),

        ("S11_cross_module_read",
         '<select id="readContractData">SELECT c.contract_code, c.contract_name FROM sys_contract c</select>',
         ["CROSS_MODULE_READ:sys_contract"]),

        ("S12_cross_module_write",
         '<update id="updateContractFromPurchase">UPDATE sys_contract SET status=#{status} WHERE contract_id=#{contractId}</update>',
         ["ARCH_003_VIOLATION:sys_contract"]),

        ("S13_registered_exception",
         '<select id="selectReceiptByAcceptId">SELECT * FROM st_purchase_receipt_head WHERE receipt_id IN (SELECT receipt_id FROM contract_exec_report_ref WHERE accept_id=#{acceptId})</select>',
         ["COMPLIANT:st_purchase_receipt_head", "COMPLIANT:contract_exec_report_ref"]),

        ("S14_dynamic_unknown",
         '<select id="complexQuery">SELECT * FROM <trim prefix="(" suffix=")"><choose><when test="flag">st_purchase_order_head</when><otherwise>st_arrival_accept_head</otherwise></choose></trim> WHERE 1=1</select>',
         ["COMPLIANT:st_purchase_order_head", "COMPLIANT:st_arrival_accept_head"]),
    ]

    for name, xml_content, expected_tables in cases:
        fname = f"/tmp/aegis_p3c_test_{name}.xml"
        with open(fname, "w") as f:
            f.write(f'<?xml version="1.0"?><!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" "http://mybatis.org/dtd/mybatis-3-mapper.dtd"><mapper namespace="com.ruoyi.system.mapper.purchase.TestMapper">{xml_content}</mapper>')
        
        parsed = parse_mapper_xml(fname)
        actual = set()
        for op in parsed.get("operations", []):
            actual.add(f"{op['classification']}:{op['table']}")
        
        expected_set = set(expected_tables)
        match = actual == expected_set
        status = "PASS" if match else "FAIL"
        results[name] = status
        
        mark = "✓" if match else "✗"
        print(f"  [{status}] {name}: {mark}")
        if not match:
            print(f"         Expected: {sorted(expected_set)}")
            print(f"         Got:      {sorted(actual)}")
            missing = expected_set - actual
            extra = actual - expected_set
            if missing: print(f"         Missing:  {sorted(missing)}")
            if extra: print(f"         Extra:    {sorted(extra)}")

        # Clean up test file
        os.remove(fname)

    passed = sum(1 for v in results.values() if v == "PASS")
    print(f"\n  Results: {passed}/{len(results)} PASS")
    return results


# ---- Full Scan ----

def scan_all_mappers():
    """Scan all Mapper XML files and report ARCH-003 findings."""
    all_parsed = []
    findings = []
    stats = {"total": 0, "parsed": 0, "errors": 0, "cross_module_reads": 0, "cross_module_writes": 0, "unresolved": 0, "dynamic_unknown": 0}

    for root_dir, dirs, files in os.walk(MAPPER_ROOT):
        for fname in files:
            if not fname.endswith(".xml"):
                continue
            fpath = os.path.join(root_dir, fname)
            stats["total"] += 1
            parsed = parse_mapper_xml(fpath)
            all_parsed.append(parsed)

            if parsed["status"] == "PARSE_ERROR":
                stats["errors"] += 1
                findings.append({"type": "PARSE_ERROR", "file": parsed["file"], "detail": parsed.get("error", "")})
                continue

            stats["parsed"] += 1
            stats["unresolved"] += parsed.get("unresolved_fragments", 0)
            stats["dynamic_unknown"] += parsed.get("dynamic_unknown", 0)

            for op in parsed.get("operations", []):
                if op["classification"] == "CROSS_MODULE_READ":
                    stats["cross_module_reads"] += 1
                    findings.append({
                        "type": "CROSS_MODULE_READ",
                        "rule": "ARCH-003",
                        "file": parsed["file"],
                        "namespace": parsed["namespace"],
                        "operation": op["operation"],
                        "table": op["table"],
                        "table_owner": op["table_owner"],
                        "mapper_module": parsed["module"],
                        "classification": "EXISTING" if op["table_owner"] == "contract" and parsed["module"] == "purchase" else "UNKNOWN",
                    })
                elif op["classification"] == "ARCH_003_VIOLATION":
                    stats["cross_module_writes"] += 1
                    findings.append({
                        "type": "CROSS_MODULE_WRITE",
                        "rule": "ARCH-003",
                        "file": parsed["file"],
                        "namespace": parsed["namespace"],
                        "operation": op["operation"],
                        "table": op["table"],
                        "table_owner": op["table_owner"],
                        "mapper_module": parsed["module"],
                        "classification": "NEW_VIOLATION",
                    })

    return stats, findings, all_parsed


# ---- Main ----

def json_serializable_key(k):
    return str(k)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "scan"

    if cmd == "test":
        test_fourteen_scenarios()
    elif cmd == "scan":
        print("=== P3-C MyBatis XML Structural Scan ===")
        stats, findings, all_parsed = scan_all_mappers()
        print(f"\n  Mapper XMLs: {stats['total']} total, {stats['parsed']} parsed, {stats['errors']} errors")
        print(f"  Cross-module reads:  {stats['cross_module_reads']}")
        print(f"  Cross-module writes: {stats['cross_module_writes']}")
        print(f"  Unresolved fragments: {stats['unresolved']}")
        print(f"  Dynamic/unknown:      {stats['dynamic_unknown']}")

        if findings:
            print(f"\n  Top findings:")
            for f in findings[:10]:
                print(f"    [{f['type']}] {f.get('namespace','?')} {f.get('operation','?')} → {f.get('table','?')} (owner={f.get('table_owner','?')}) [{f.get('classification','?')}]")

        # Write JSON
        output = {"version": "0.3.0-draft", "mode": "observe", "stats": {k: v for k, v in stats.items()}, "findings": findings}
        json_path = f"{ROOT}/.aegis/assessments/architecture/p3c-scan.json"
        os.makedirs(os.path.dirname(json_path), exist_ok=True)
        with open(json_path, "w") as f:
            json.dump(output, f, indent=2, ensure_ascii=False, default=str)
        print(f"\n  JSON: {json_path}")
    else:
        print("Usage: python3 mapper-check.py [test|scan]")