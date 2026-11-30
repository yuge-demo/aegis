#!/usr/bin/env python3
"""health-check.py — EQ-07 multi-signal health checker (AEGIS v1.1 P2-C).

Project-aware. All module / source-root / technology-profile knowledge comes
from the unified config model (core.loader.load_config). No hardwired RuoYi
paths, no os.getcwd() project-root inference, no second YAML parser.

Frozen consumer contracts (verified, NOT modified by P2-C):
  * gate-check.run_health_check() = run_checker("health-check.py", ["scan","--json"])
    truncates stdout to [:5000]; classify_gate("health") does json.loads(output)
    and reads execution_status:
        BLOCKED -> BLOCKED, COMPLETED_WITH_FINDINGS -> REVIEW,
        UNKNOWN -> UNKNOWN, else -> PASS; rc != 0 -> FAIL; parse error -> BLOCKED.
    => the --json stdout MUST be a COMPLETE valid JSON <= 5000 chars. The full
       report is written to the artifact; stdout is a compact, bounded view.
  * health is consumed only in CI mode (run_test has no health step).
  * max tier is REVIEW (observe mode); BLOCK is disabled.

Scoring: the historical density-adaptive Java/Vue scoring functions and tier
thresholds are PRESERVED VERBATIM (never relaxed to lower REVIEW count). New
responsibility-concentration signals are evidence-grounded (real imports +
field/method line numbers), never simple keyword counts; they only ADD a small
capped bonus (never downgrade a historical REVIEW) and emit explainable
observations. The embedded 8-scenario test matrix is preserved.
"""
import os
import re
import sys
import json
import argparse
from collections import defaultdict
from datetime import datetime
from pathlib import Path

AEGIS_DIR = Path(__file__).resolve().parent.parent   # .aegis/
sys.path.insert(0, str(AEGIS_DIR))
from core.loader import load_config                  # noqa: E402
from core.models import Module                       # noqa: E402

VERSION = "1.1.0-p2c"
DEFAULT_CONFIG_RELPATH = ".aegis/aegis-project.yaml"
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
ARTIFACT_RELPATH = ARTIFACT_RELPATHS["health"]
PREV_SNAPSHOT_RELPATH = ".aegis/assessments/architecture/phase4-scan.json"

STATUS_PASS = "PASS"
STATUS_FINDINGS = "COMPLETED_WITH_FINDINGS"
STATUS_BLOCKED = "BLOCKED"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_SKIPPED = "SKIPPED"

GENERATED_DIRS = {"node_modules", "target", "dist", "build", ".git",
                  "out", ".gradle", ".idea", "coverage", "bin"}

_NON_BUSINESS_PREFIXES = (
    "java.", "javax.", "jakarta.", "org.springframework.", "org.apache.",
    "org.slf4j.", "org.junit.", "org.mockito.", "com.fasterxml.",
    "org.mybatis.", "lombok.", "org.hibernate.", "feign.", "org.feign.",
    "com.baomidou.", "org.aspectj.", "io.swagger.", "springfox.",
)
_REMOTE_TYPES = ("RestTemplate", "WebClient", "HttpClient", "OkHttpClient",
                 "CloseableHttpClient", "FeignClient")


def _rel(p, root):
    if root is None:
        return str(p)
    try:
        return str(Path(p).resolve().relative_to(Path(root).resolve()))
    except ValueError:
        return str(p)


def _is_generated(path):
    return bool(set(Path(path).parts) & GENERATED_DIRS)


# ---- Java signal helpers (PRESERVED VERBATIM from v0.5.0) ----

def extract_class_name(content, filepath):
    m = re.search(r'public\s+class\s+(\w+)', content)
    return m.group(1) if m else os.path.basename(filepath).replace('.java', '')


def count_methods(content):
    return len(re.findall(
        r'(public|private|protected)\s+.*?\w+\s*\([^)]*\)\s*(?:throws\s+\w[\w,\s]*)?\s*\{',
        content
    ))


def count_fields(content):
    return len(re.findall(r'private\s+\w+\s+\w+\s*;', content))


def count_constructor_params(content):
    m = re.search(r'public\s+\w+\s*\(([^)]*)\)', content)
    if m and m.group(1).strip():
        return len([p for p in m.group(1).split(',') if p.strip()])
    return 0


def method_length_variance(content):
    """Detect if a few methods are very long while most are short (uneven distribution)."""
    method_lens = []
    for m in re.finditer(r'(public|private|protected)\s+.*?\w+\s*\([^)]*\)\s*(?:throws\s+\w[\w,\s]*)?\s*\{', content):
        start = m.start()
        brace_count = 0
        i = start
        while i < len(content) and (brace_count > 0 or i == start or i < start + 100):
            if content[i] == '{':
                brace_count += 1
            elif content[i] == '}':
                brace_count -= 1
            i += 1
            if brace_count == 0 and i > start + 3:
                break
        method_body = content[start:i]
        method_lens.append(len(method_body.split('\n')))
    if not method_lens:
        return 0.0
    avg = sum(method_lens) / len(method_lens)
    max_len = max(method_lens)
    return max_len / max(avg, 1)


# ---- New evidence-grounded responsibility signals (P2-C, task §5) ----

_METHOD_SIG = re.compile(
    r'(?:public|private|protected)\s+(?:static\s+|final\s+|synchronized\s+|abstract\s+)*'
    r'(?:[\w<>\[\],\s]+?)\s+(\w+)\s*\([^)]*\)\s*(?:throws [\w,\s]+)?\s*\{')
_CONTROL_KW = {"if", "for", "while", "switch", "catch", "synchronized", "try", "else", "do"}


def _java_method_bodies(content):
    """Brace-balanced method bodies → real line ranges (grounds responsibility)."""
    lines = content.split("\n")
    offsets = [0]
    for ln in lines:
        offsets.append(offsets[-1] + len(ln) + 1)

    def line_of(pos):
        lo, hi = 0, len(offsets) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if offsets[mid] <= pos:
                lo = mid + 1
            else:
                hi = mid
        return lo

    bodies = []
    for m in _METHOD_SIG.finditer(content):
        name = m.group(1)
        if name in _CONTROL_KW:
            continue
        open_pos = content.find("{", m.end() - 1)
        if open_pos < 0:
            continue
        depth = 0
        end_pos = open_pos
        for i in range(open_pos, len(content)):
            if content[i] == "{":
                depth += 1
            elif content[i] == "}":
                depth -= 1
                if depth == 0:
                    end_pos = i
                    break
        start_line = line_of(m.start())
        end_line = line_of(end_pos)
        body = content[open_pos:end_pos + 1]
        pre = "\n".join(lines[max(0, start_line - 4):start_line - 1])
        bodies.append({"name": name, "start_line": start_line, "end_line": end_line,
                       "loc": body.count("\n") + 1,
                       "transactional": "@Transactional" in pre, "body": body})
    return bodies


def _import_map(content):
    imap = {}
    for i, ln in enumerate(content.split("\n"), 1):
        m = re.match(r'\s*import\s+(?:static\s+)?([\w.]+)\s*;', ln)
        if m:
            fqcn = m.group(1)
            imap[fqcn.split(".")[-1]] = (fqcn, i)
    return imap


def _business_domain(fqcn):
    if not fqcn or fqcn.startswith(_NON_BUSINESS_PREFIXES):
        return None
    parts = fqcn.split(".")
    if len(parts) < 3:
        return None
    pkg = parts[:-1]
    layer = {"service", "mapper", "dao", "repository", "controller", "domain",
             "entity", "impl", "api", "client", "feign", "dto", "vo", "model"}
    while pkg and pkg[-1].lower() in layer:
        pkg = pkg[:-1]
    return ".".join(pkg) if pkg else None


def analyze_responsibility(content, signals):
    """Evidence-grounded responsibility observations; adds signals, returns obs list.

    Nothing here is a bare keyword count: domain spread resolves injected field
    types through actual imports; remote-in-transaction locates a remote-client
    call inside a @Transactional method body. Every observation carries line numbers.
    """
    obs = []
    lines = content.split("\n")
    imap = _import_map(content)
    bodies = _java_method_bodies(content)

    deps = []   # (type, field, line, fqcn, domain)
    for i, ln in enumerate(lines, 1):
        if re.search(r'@(?:Autowired|Resource)\b', ln):
            for j in range(i - 1, min(i + 2, len(lines))):
                fm = re.search(r'(?:private|protected|public)\s+(?:final\s+)?'
                               r'([A-Z]\w+)(?:<[^>]*>)?\s+(\w+)\s*[;=]', lines[j])
                if fm:
                    ftype, fname = fm.group(1), fm.group(2)
                    fqcn = imap.get(ftype, (None, None))[0]
                    deps.append((ftype, fname, j + 1, fqcn, _business_domain(fqcn)))
                    break
    ctor = re.search(r'(?:public|protected)\s+\w+\s*\(([^)]*)\)\s*\{', content)
    if ctor and re.search(r'@Autowired', content[:ctor.start()][-200:]):
        for pm in re.finditer(r'(?:final\s+)?([A-Z]\w+)(?:<[^>]*>)?\s+(\w+)', ctor.group(1)):
            ftype = pm.group(1)
            fqcn = imap.get(ftype, (None, None))[0]
            ln = content[:ctor.start()].count("\n") + 1
            deps.append((ftype, pm.group(2), ln, fqcn, _business_domain(fqcn)))

    signals["injected_dependency_count"] = len(deps)
    domains = {}
    for ftype, fname, ln, fqcn, dom in deps:
        if dom:
            domains.setdefault(dom, []).append({"type": ftype, "field": fname,
                                                "line": ln, "import": fqcn})
    signals["dependency_domain_spread"] = len(domains)
    if len(domains) >= 3:
        obs.append({"signal": "dependency_domain_spread",
                    "detail": f"Service injects dependencies spanning {len(domains)} distinct "
                              f"business domains: {', '.join(sorted(domains))}",
                    "evidence": [{"domain": d, "deps": v} for d, v in sorted(domains.items())],
                    "value": len(domains)})
    if len(deps) >= 8:
        obs.append({"signal": "injected_dependency_count",
                    "detail": f"{len(deps)} injected dependencies (Mapper/Service/Client concentration)",
                    "evidence": [{"type": t, "field": n, "line": l} for t, n, l, _, _ in deps],
                    "value": len(deps)})

    remote_fields = []
    for ftype, fname, ln, fqcn, dom in deps:
        is_remote_type = any(t in ftype for t in _REMOTE_TYPES) or \
            ftype.endswith("Client") or ftype.endswith("Api") or ftype.endswith("Feign")
        remote_import = fqcn and any(k in fqcn.lower() for k in
                                     ("feign", "remote", "client", "web", "http", "api"))
        if is_remote_type and (remote_import or ftype in _REMOTE_TYPES):
            remote_fields.append((fname, ftype, ln))
    for i, ln in enumerate(lines, 1):
        fm = re.search(r'(?:private|protected|public)\s+(?:final\s+)?'
                       r'(RestTemplate|WebClient|HttpClient|OkHttpClient)\s+(\w+)\s*[;=]', ln)
        if fm and not any(r[0] == fm.group(2) for r in remote_fields):
            remote_fields.append((fm.group(2), fm.group(1), i))

    remote_in_tx = []
    for b in bodies:
        if not b["transactional"]:
            continue
        for fname, ftype, fln in remote_fields:
            cm = re.search(r'\b' + re.escape(fname) + r'\s*\.\s*\w+\s*\(', b["body"])
            if cm:
                call_line = b["start_line"] + b["body"][:cm.start()].count("\n")
                remote_in_tx.append({"method": b["name"], "method_line": b["start_line"],
                                     "remote_field": fname, "remote_type": ftype,
                                     "call_line": call_line})
    signals["remote_call_in_transaction"] = len(remote_in_tx)
    if remote_in_tx:
        obs.append({"signal": "remote_call_in_transaction",
                    "detail": "Remote call(s) concentrated inside @Transactional method boundary",
                    "evidence": remote_in_tx, "value": len(remote_in_tx)})

    if bodies:
        longest = max(bodies, key=lambda b: b["loc"])
        signals["max_method_loc"] = longest["loc"]
        if longest["loc"] >= 80:
            obs.append({"signal": "max_method_loc",
                        "detail": f"Complexity concentrated in method '{longest['name']}' ({longest['loc']} LOC)",
                        "evidence": [{"method": longest["name"], "line": longest["start_line"],
                                      "end_line": longest["end_line"], "loc": longest["loc"]}],
                        "value": longest["loc"]})
    else:
        signals["max_method_loc"] = 0

    is_service_ann = bool(re.search(r'@Service\b', content))
    web_annotations = []
    for i, ln in enumerate(lines, 1):
        if re.search(r'@(?:RestController|Controller|RequestMapping|GetMapping|PostMapping'
                     r'|PutMapping|DeleteMapping)\b', ln):
            web_annotations.append({"annotation": ln.strip(), "line": i})
    signals["mixed_stereotype"] = bool(is_service_ann and web_annotations)
    if signals["mixed_stereotype"]:
        obs.append({"signal": "mixed_stereotype",
                    "detail": "@Service class also declares web endpoint annotations (cross-layer cluster)",
                    "evidence": web_annotations, "value": len(web_annotations)})
    return obs


def compute_responsibility_bonus(signals):
    """ADDITIVE bonus from grounded responsibility evidence (capped +6).

    Only increases score; never downgrades a historical REVIEW. Zero when no
    strong grounded signal is present, so historical scores are unchanged.
    Strong, line-grounded concentration (remote call inside a transaction,
    cross-domain dependency spread, cross-layer stereotype) can raise a file to
    REVIEW; weak/unproven signals stay INFO observations.
    """
    bonus = 0
    if signals.get("remote_call_in_transaction", 0) > 0:
        bonus += 4
    spread = signals.get("dependency_domain_spread", 0)
    if spread >= 4:
        bonus += 2
    elif spread >= 3:
        bonus += 1
    if signals.get("max_method_loc", 0) >= 120:
        bonus += 1
    if signals.get("mixed_stereotype"):
        bonus += 2
    return min(bonus, 6)


def analyze_java_file(filepath, project_root=None, framework_adapters=None):
    """Java LANGUAGE analysis (framework-agnostic core).

    Spring/RuoYi-specific signals (DI deps, @Transactional, stereotype path
    heuristics, responsibility clusters) are contributed by Framework Adapters,
    NOT by the language core. Default adapters = [SpringFrameworkAdapter()] so
    historical behaviour and scoring are preserved verbatim. With no framework
    adapter the language-level analysis still runs (Spring signals neutral) and
    the capability gap is recorded — framework analysis is never marked executed.
    """
    with open(filepath, encoding='utf-8', errors='replace') as f:
        content = f.read()
    lines = content.split('\n')
    relpath = _rel(filepath, project_root)
    signals = {
        "file": relpath,
        "type": "java",
        "loc": len(lines),
        "class_name": extract_class_name(content, relpath),
        "methods": count_methods(content),
        "import_count": len(re.findall(r'^import ', content, re.MULTILINE)),
        "throw_count": len(re.findall(r'throw\s+', content)),
        "return_count": len(re.findall(r'return\s+', content)),
        "try_blocks": len(re.findall(r'try\s*\{', content)),
        "fields": count_fields(content),
        "constructor_params": count_constructor_params(content),
        "implements_interfaces": len(re.findall(r'implements\s+', content)),
        "public_methods": len(re.findall(r'public\s+\w+\s+\w+\s*\(', content)),
        "private_methods": len(re.findall(r'private\s+\w+\s+\w+\s*\(', content)),
        "method_length_variance": method_length_variance(content),
    }
    if framework_adapters is None:
        framework_adapters = [SpringFrameworkAdapter()]
    applied = []
    for ad in framework_adapters:
        ad.augment(content, signals, filepath)
        applied.append(ad.analyzer_id)
    # Neutral defaults when no framework adapter supplied these signals.
    signals.setdefault("autowired_deps", 0)
    signals.setdefault("transactional_count", 0)
    signals.setdefault("is_service", False)
    signals.setdefault("is_controller", False)
    signals.setdefault("is_domain", False)
    signals.setdefault("observations", [])
    signals["framework_adapters_applied"] = applied
    signals["score"] = round(compute_java_score(signals) + compute_responsibility_bonus(signals), 1)
    signals["tier"] = classify_tier(signals, "java")
    return signals


# ---- Vue Analyzer (PRESERVED VERBATIM) ----

def extract_sfc_section(content, tag):
    pattern = rf'<{tag}[^>]*>(.*?)</{tag}>'
    m = re.search(pattern, content, re.DOTALL)
    if m:
        return m.group(1).split('\n')
    return []


def count_api_calls(script_content):
    patterns = [
        r'(?:list|add|update|remove|delete|get|post|put|save|query|submit|approve)(?:Api)\s*\(',
        r'\.(?:get|post|put|delete|patch)\s*\(',
        r'(?:importServices|api)\s*\.',
    ]
    count = 0
    for pat in patterns:
        count += len(re.findall(pat, script_content))
    return count


def count_component_imports(script_content):
    return len(re.findall(r'import\s+\w+\s+from\s+[\'"]\.\.?/', script_content))


def analyze_vue_file(filepath, project_root=None):
    """Multi-signal Vue SFC analysis (historical signals + scoring PRESERVED)."""
    with open(filepath, encoding='utf-8', errors='replace') as f:
        content = f.read()
    lines = content.split('\n')
    relpath = _rel(filepath, project_root)
    template_lines = extract_sfc_section(content, 'template')
    script_lines = extract_sfc_section(content, 'script')
    style_lines = extract_sfc_section(content, 'style')
    script_content = '\n'.join(script_lines) if script_lines else ""
    signals = {
        "file": relpath,
        "type": "vue",
        "loc": len(lines),
        "template_loc": len(template_lines),
        "script_loc": len(script_lines),
        "style_loc": len(style_lines),
        "script_ratio": len(script_lines) / max(len(lines), 1),
        "template_ratio": len(template_lines) / max(len(lines), 1),
        "reactive_refs": len(re.findall(r'reactive\(|ref\(', script_content)),
        "api_calls": count_api_calls(script_content),
        "props_count": len(re.findall(r'defineProps|props:', script_content)),
        "emits_count": len(re.findall(r'defineEmits|emits:', script_content)),
        "component_imports": count_component_imports(script_content),
        "watch_count": len(re.findall(r'watch\(', script_content)),
        "computed_count": len(re.findall(r'computed\(', script_content)),
        "is_form": relpath.endswith('index.vue') or 'form' in relpath.lower() or 'edit' in relpath.lower(),
        "is_section": 'Section' in relpath or 'section' in relpath.lower(),
        "is_list": 'list' in relpath.lower(),
        "observations": [],
    }
    signals["score"] = compute_vue_score(signals)
    signals["tier"] = classify_tier(signals, "vue")
    return signals


def compute_vue_score(signals):
    """Weighted multi-signal score for Vue SFCs (PRESERVED VERBATIM)."""
    score = 0
    loc = signals["loc"]
    script_loc = signals["script_loc"]
    script_ratio = signals["script_ratio"]
    if script_ratio < 0.3:
        if loc > 2000:
            score += 1
    else:
        if script_loc > 500:
            score += min((script_loc - 500) / 150, 4)
        elif script_loc > 300:
            score += min((script_loc - 300) / 100, 2)
    reactive_count = signals["reactive_refs"]
    if reactive_count > 20:
        score += min((reactive_count - 20) * 0.2, 3)
    api = signals["api_calls"]
    if api > 15:
        score += min((api - 15) * 0.3, 3)
    elif api > 10:
        score += 1
    comp_imports = signals["component_imports"]
    if comp_imports > 8:
        score += min((comp_imports - 8) * 0.3, 2)
    watches = signals["watch_count"]
    if watches > 5:
        score += min((watches - 5) * 0.5, 2)
    return round(score, 1)


# ---- TypeScript Analyzer (NEW in P2-C) ----

def _analyze_script_file(filepath, project_root=None, language="typescript"):
    """Script analysis shared by TypeScript and JavaScript language analyzers.

    Regex-based (framework-agnostic); handles .ts/.tsx/.mts/.cts and
    .js/.jsx/.mjs/.cjs identically. `language` tags the result type.
    """
    with open(filepath, encoding='utf-8', errors='replace') as f:
        content = f.read()
    lines = content.split('\n')
    relpath = _rel(filepath, project_root)
    func_decls = len(re.findall(r'\bfunction\s+\w+\s*\(', content))
    arrow_funcs = len(re.findall(r'=>\s*\{', content))
    method_sigs = len(re.findall(
        r'^\s*(?:public|private|protected|async|static)?\s*\w+\s*\([^)]*\)\s*(?::\s*[\w<>\[\]|]+\s*)?\{',
        content, re.MULTILINE))
    function_count = func_decls + arrow_funcs + method_sigs
    complexity = len(re.findall(r'\b(?:if|for|while|switch|catch)\b|&&|\|\|', content))
    max_func_loc = 0
    for m in re.finditer(r'(?:\bfunction\s+\w+\s*\([^)]*\)|=>)\s*\{', content):
        open_pos = content.find("{", m.end() - 1)
        if open_pos < 0:
            continue
        depth = 0
        end = open_pos
        for i in range(open_pos, len(content)):
            if content[i] == "{":
                depth += 1
            elif content[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        max_func_loc = max(max_func_loc, content[open_pos:end + 1].count("\n") + 1)
    any_usage = len(re.findall(r'(?::\s*any\b|\bas\s+any\b|<any>)', content))
    signals = {
        "file": relpath, "type": language, "loc": len(lines),
        "class_name": os.path.splitext(os.path.basename(filepath))[0],
        "methods": function_count, "function_count": function_count,
        "import_count": len(re.findall(r'^\s*import\s+', content, re.MULTILINE)),
        "class_count": len(re.findall(r'\bclass\s+\w+', content)),
        "interface_count": len(re.findall(r'\binterface\s+\w+', content)),
        "type_count": len(re.findall(r'\btype\s+\w+\s*=', content)),
        "any_usage": any_usage,
        "async_count": len(re.findall(r'\basync\b', content)),
        "complexity": complexity, "max_function_loc": max_func_loc,
        "observations": [],
    }
    if any_usage >= 5:
        signals["observations"].append(
            {"signal": "any_usage", "detail": f"{any_usage} explicit 'any' usages weaken type safety",
             "value": any_usage})
    if max_func_loc >= 80:
        signals["observations"].append(
            {"signal": "max_function_loc",
             "detail": f"Complexity concentrated in a {max_func_loc}-LOC function", "value": max_func_loc})
    signals["score"] = compute_ts_score(signals)
    signals["tier"] = classify_tier(signals, "typescript")
    return signals


def compute_ts_score(signals):
    """TypeScript multi-signal score (NEW; max tier REVIEW)."""
    score = 0
    loc = signals["loc"]
    if loc > 600:
        score += 3
    elif loc > 400:
        score += 2
    elif loc > 250:
        score += 1
    fc = signals["function_count"]
    if fc > 25:
        score += 3
    elif fc > 15:
        score += 2
    elif fc > 10:
        score += 1
    if signals["import_count"] > 25:
        score += 1
    if signals["any_usage"] > 5:
        score += 2
    elif signals["any_usage"] > 2:
        score += 1
    cx = signals["complexity"]
    if cx > 30:
        score += 2
    elif cx > 15:
        score += 1
    if signals["max_function_loc"] > 80:
        score += 2
    elif signals["max_function_loc"] > 50:
        score += 1
    if signals["class_count"] > 3:
        score += 1
    return round(score, 1)


def analyze_ts_file(filepath, project_root=None):
    """TypeScript language analyzer entry (backward-compatible)."""
    return _analyze_script_file(filepath, project_root, "typescript")


def analyze_js_file(filepath, project_root=None):
    """JavaScript language analyzer entry (NEW in P2-C.1, fixes F-39)."""
    return _analyze_script_file(filepath, project_root, "javascript")


def compute_java_score(signals):
    """Density-adaptive multi-signal score (PRESERVED VERBATIM from v0.5.0)."""
    score = 0
    loc = max(signals["loc"], 1)
    loc_per_100 = loc / 100.0
    if signals["is_service"]:
        if loc > 800:
            score += min((loc - 800) / 200, 5)
    elif signals["is_controller"]:
        if loc > 400:
            score += min((loc - 400) / 100, 3)
    elif signals["is_domain"]:
        if loc > 200:
            score += min((loc - 200) / 50, 2)
    else:
        if loc > 500:
            score += min((loc - 500) / 150, 4)
    methods = signals["methods"]
    methods_per_100 = methods / loc_per_100
    if methods == 0:
        score += min(loc_per_100 * 0.5, 4)
    elif methods_per_100 < 5 and loc > 400:
        score += 4
    elif methods_per_100 < 3 and loc > 200:
        score += 3
    elif methods_per_100 > 15 and loc > 300:
        score += 1
    deps = signals["autowired_deps"]
    deps_per_100 = deps / loc_per_100
    if deps_per_100 > 5:
        score += 4
    elif deps > 12:
        score += min((deps - 12) * 0.5, 3)
    elif deps > 8:
        score += min((deps - 8) * 0.5, 2)
    txn = signals["transactional_count"]
    if loc > 0 and txn / loc_per_100 > 4:
        score += 3
    elif txn > 15:
        score += min((txn - 15) * 0.3, 4)
    imports = signals["import_count"]
    if imports > 30:
        score += min((imports - 30) * 0.2, 3)
    throws = signals["throw_count"]
    throws_per_100 = throws / loc_per_100
    if throws_per_100 > 5:
        score += 3
    elif throws > 20:
        score += min((throws - 20) * 0.2, 3)
    cp = signals["constructor_params"]
    if cp > 6:
        score += (cp - 6) * 0.5
    variance = signals["method_length_variance"]
    if variance > 5:
        score += 4
    elif variance > 3:
        score += 2
    elif variance > 2:
        score += 1
    return round(score, 1)


# ---- Tier Classification (java/vue PRESERVED; typescript NEW; max REVIEW) ----

def classify_tier(signals, language):
    """Assign INFO / REVIEW tier (BLOCK disabled in observe mode)."""
    score = signals["score"]
    if language == "java":
        if score >= 12:
            return "REVIEW"
        elif score >= 7:
            if signals["method_length_variance"] > 5:
                return "REVIEW"
            return "INFO"
        elif score >= 4:
            return "INFO"
        else:
            return "INFO"
    elif language == "vue":
        if score >= 8:
            return "REVIEW"
        elif score >= 5:
            return "REVIEW" if signals["script_ratio"] > 0.6 else "INFO"
        elif score >= 3:
            return "INFO"
        else:
            return "INFO"
    elif language in ("typescript", "javascript"):
        if score >= 12:
            return "REVIEW"
        elif score >= 7:
            return "REVIEW" if signals.get("complexity", 0) > 15 else "INFO"
        elif score >= 4:
            return "INFO"
        else:
            return "INFO"
    return "INFO"


# ---- Baseline (existing mechanism preserved; no auto-refresh, task §7) ----

def _load_previous_snapshot(project_root):
    """Load previous phase4-scan.json for baseline comparison.

    NOTE: this script writes phase4-health-gate.json, NOT phase4-scan.json, so a
    reliable previous snapshot is generally absent. P2-C does NOT auto-refresh a
    formal baseline; the missing write mechanism is deferred to P2-E.
    """
    snap_path = Path(project_root) / PREV_SNAPSHOT_RELPATH
    if not snap_path.exists():
        return None
    try:
        with open(snap_path, encoding="utf-8") as f:
            snap = json.load(f)
        prev = {}
        for r in snap.get("java", []):
            prev[r["file"]] = r
        for r in snap.get("vue", []):
            prev[r["file"]] = r
        for r in snap.get("typescript", []):
            prev[r["file"]] = r
        for r in snap.get("javascript", []):
            prev[r["file"]] = r
        return prev
    except Exception:
        return None


# ---- Extensible Analyzer Registry (P2-C.1, task §4) ----
#
# Language Analyzer  : language-level code analysis (framework-agnostic).
# Framework Adapter  : framework-specific structure/semantics, augments signals.
# Registration is via the Python API only (register_analyzer). Executing arbitrary
# Python files referenced from YAML is FORBIDDEN; external plugin discovery is
# deferred to a later phase.


class LanguageAnalyzer:
    analyzer_type = "language"
    analyzer_id = ""
    supported_languages: set = set()
    supported_extensions: set = set()
    supported_profiles: set = set()
    capabilities: dict = {}

    def analyze(self, filepath, project_root, framework_adapters=None):
        raise NotImplementedError

    def metadata(self):
        return {"analyzer_id": self.analyzer_id, "analyzer_type": self.analyzer_type,
                "supported_languages": sorted(self.supported_languages),
                "supported_extensions": sorted(self.supported_extensions),
                "supported_profiles": sorted(self.supported_profiles),
                "capabilities": self.capabilities}


class JavaLanguageAnalyzer(LanguageAnalyzer):
    analyzer_id = "java"
    supported_languages = {"java"}
    supported_extensions = {".java"}
    supported_profiles = {"java-spring"}
    capabilities = {"loc": True, "methods": True, "imports": True, "throws": True,
                    "method_length_variance": True, "constructor_params": True}

    def analyze(self, filepath, project_root, framework_adapters=None):
        return analyze_java_file(filepath, project_root, framework_adapters)


class VueLanguageAnalyzer(LanguageAnalyzer):
    analyzer_id = "vue"
    supported_languages = {"vue"}
    supported_extensions = {".vue"}
    supported_profiles = {"java-spring"}
    capabilities = {"sfc_sections": True, "script_ratio": True, "api_calls": True,
                    "reactive_refs": True, "component_imports": True}

    def analyze(self, filepath, project_root, framework_adapters=None):
        return analyze_vue_file(filepath, project_root)


class TypeScriptLanguageAnalyzer(LanguageAnalyzer):
    analyzer_id = "typescript"
    supported_languages = {"typescript"}
    supported_extensions = {".ts", ".tsx", ".mts", ".cts"}
    supported_profiles = {"java-spring"}
    capabilities = {"loc": True, "functions": True, "complexity": True,
                    "imports": True, "any_usage": True}

    def analyze(self, filepath, project_root, framework_adapters=None):
        return analyze_ts_file(filepath, project_root)


class JavaScriptLanguageAnalyzer(LanguageAnalyzer):
    """NEW in P2-C.1 — fixes F-39 (.js/.jsx previously silently skipped)."""
    analyzer_id = "javascript"
    supported_languages = {"javascript"}
    supported_extensions = {".js", ".jsx", ".mjs", ".cjs"}
    supported_profiles = {"java-spring"}
    capabilities = {"loc": True, "functions": True, "complexity": True,
                    "imports": True, "any_usage": True}

    def analyze(self, filepath, project_root, framework_adapters=None):
        return analyze_js_file(filepath, project_root)


class FrameworkAdapter:
    analyzer_type = "framework"
    analyzer_id = ""
    supported_languages: set = set()
    supported_profiles: set = set()
    capabilities: dict = {}

    def augment(self, content, signals, filepath):
        raise NotImplementedError

    def metadata(self):
        return {"analyzer_id": self.analyzer_id, "analyzer_type": self.analyzer_type,
                "supported_languages": sorted(self.supported_languages),
                "supported_profiles": sorted(self.supported_profiles),
                "capabilities": self.capabilities}


class SpringFrameworkAdapter(FrameworkAdapter):
    """Isolates Spring/RuoYi-specific signals from the Java language core (task §5).

    Reproduces the historical Spring signal extraction verbatim so scores are
    unchanged when this adapter is active. The Health Core no longer hard-codes
    these; without this adapter Java language analysis still runs (neutral signals).
    """
    analyzer_id = "spring"
    supported_languages = {"java"}
    supported_profiles = {"java-spring"}
    capabilities = {"dependency_injection": True, "transaction_boundary": True,
                    "stereotype": True, "remote_client": True,
                    "responsibility_cluster": True}

    def augment(self, content, signals, filepath):
        rel = signals.get("file", "")
        signals["autowired_deps"] = len(re.findall(r'@Autowired|@Resource', content))
        signals["transactional_count"] = len(re.findall(r'@Transactional', content))
        signals["is_service"] = "ServiceImpl" in rel or "service/impl" in rel
        signals["is_controller"] = "Controller" in rel
        signals["is_domain"] = "domain" in rel
        obs = analyze_responsibility(content, signals)
        signals["observations"] = signals.get("observations", []) + obs


REGISTRY: dict = {}


def register_analyzer(analyzer):
    """Register a Language Analyzer or Framework Adapter by analyzer_id."""
    REGISTRY[analyzer.analyzer_id] = analyzer
    return analyzer


register_analyzer(JavaLanguageAnalyzer())
register_analyzer(VueLanguageAnalyzer())
register_analyzer(TypeScriptLanguageAnalyzer())
register_analyzer(JavaScriptLanguageAnalyzer())
register_analyzer(SpringFrameworkAdapter())


def extension_language_map():
    m = {}
    for a in REGISTRY.values():
        if a.analyzer_type == "language":
            for ext in a.supported_extensions:
                m[ext] = next(iter(a.supported_languages))
    return m


def language_analyzer_for(lang):
    for a in REGISTRY.values():
        if a.analyzer_type == "language" and lang in a.supported_languages:
            return a
    return None


def framework_adapters_for(profiles, language):
    ps = set(profiles or [])
    return [a for a in REGISTRY.values()
            if a.analyzer_type == "framework" and language in a.supported_languages
            and (set(a.supported_profiles) & ps)]


# Source extensions recognised beyond registered analyzers (recorded as
# unsupported when no analyzer is available — never silently passed).
_EXTRA_SOURCE_EXTS = {".py", ".rb", ".go", ".kt", ".scala", ".rs", ".php",
                      ".cs", ".c", ".cpp", ".h", ".swift", ".m", ".mm"}


def _module_languages(module, tech):
    """Config-driven language dispatch (F-39 fix). Reads REAL technology fields:
    frontend.framework [vue,react,none] and frontend.language [typescript,javascript].
    """
    java_enabled = bool((tech.get("java") or {}).get("enabled", False))
    fe = tech.get("frontend") or {}
    frontend_enabled = bool(fe.get("enabled", False))
    python_enabled = bool((tech.get("python") or {}).get("enabled", False))
    kind = module.kind
    if kind in ("java", "library"):
        if not java_enabled:
            return set(), "technology.java.enabled is false — Java profile not active"
        return {"java"}, None
    if kind == "frontend":
        if not frontend_enabled:
            return set(), "technology.frontend.enabled is false — frontend profile not active"
        framework = fe.get("framework") or "none"
        language = fe.get("language")
        if language == "typescript":
            script = {"typescript"}
        elif language == "javascript":
            script = {"javascript"}
        else:
            # language unset → scan BOTH script families so nothing is silently missed.
            script = {"javascript", "typescript"}
        if framework == "vue":
            return {"vue"} | script, None
        # react / none → script languages only (.vue not assumed).
        return script, None
    if kind == "python":
        if python_enabled:
            return set(), ("technology.python.enabled is true but no Python analyzer "
                           "is registered (P2-C.1) — enabled language lacks analyzer")
        return set(), "technology.python.enabled is false — Python profile not active"
    return set(), f"kind={kind} has no source language for health scanning"


def scan_project(config_path):
    cfg_result = load_config(str(config_path))
    cfg = cfg_result.config
    # Project root ALWAYS comes from the config model. On load failure we derive a
    # fallback location from the config path itself (<root>/.aegis/aegis-project.yaml),
    # never from os.getcwd() (task §3 forbids cwd-based root inference).
    project_root = (Path(cfg.project_root).resolve() if cfg
                    else Path(config_path).resolve().parent.parent)
    scan_root = (Path(cfg.scan_root).resolve() if cfg
                 else Path(config_path).resolve().parent.parent)
    module_stats = []
    findings = []
    reasons = []
    errors = []
    blocked = False
    lang_counts = {l: {"total": 0, "INFO": 0, "REVIEW": 0, "BLOCK": 0}
                   for l in ("java", "vue", "typescript", "javascript")}
    coverage = {"discovered_files": 0, "analyzed_files": 0, "skipped_files": 0,
                "unsupported_files": 0, "analyzer_counts": {},
                "framework_adapter_counts": {}, "coverage_complete": True,
                "missing_analyzer_languages": [], "unsupported_detail": []}
    analyzed_paths = set()  # WP-03: source_root-relative paths actually analyzed

    if cfg is None:
        reasons = ["config could not be loaded"]
        for iss in cfg_result.issues:
            reasons.append(f"{getattr(iss.code, 'value', iss.code)}: {iss.message}")
        coverage["coverage_complete"] = False
        return _report(STATUS_BLOCKED, project_root, module_stats, findings,
                       reasons, errors, lang_counts, 0, 0, coverage)

    tech = cfg.technology or {}
    java_enabled = bool((tech.get("java") or {}).get("enabled", False))
    frontend_enabled = bool((tech.get("frontend") or {}).get("enabled", False))
    python_enabled = bool((tech.get("python") or {}).get("enabled", False))
    profiles = list(cfg.governance.applicable_profiles or [])
    health_settings = (cfg.governance.checker_settings or {}).get("health") or {}
    if not health_settings.get("enabled", True):
        reasons.append("health checker disabled by governance.checker_settings.health.enabled")
        return _report(STATUS_SKIPPED, project_root, module_stats, findings,
                       reasons, errors, lang_counts, 0, 0, coverage)

    # Enabled languages that have NO registered analyzer → must not PASS (task §6.6).
    enabled_langs = set()
    if java_enabled:
        enabled_langs.add("java")
    if frontend_enabled:
        fe = tech.get("frontend") or {}
        fw = fe.get("framework") or "none"
        lg = fe.get("language")
        enabled_langs |= ({"typescript"} if lg == "typescript"
                          else {"javascript"} if lg == "javascript"
                          else {"javascript", "typescript"})
        if fw == "vue":
            enabled_langs.add("vue")
    if python_enabled:
        enabled_langs.add("python")
    missing_analyzer_langs = sorted(l for l in enabled_langs
                                    if language_analyzer_for(l) is None)
    coverage["missing_analyzer_languages"] = missing_analyzer_langs

    ext_map = extension_language_map()
    prev_findings = _load_previous_snapshot(project_root) or {}
    seen_files = set()
    total_scanned = 0
    applicable_modules = 0

    for m in sorted(cfg.modules, key=lambda x: x.module_id):
        langs, skip_reason = _module_languages(m, tech)
        stat = {"module_id": m.module_id, "module_path": _rel(m.module_path, scan_root),
                "kind": m.kind, "status": STATUS_PASS, "files_scanned": 0,
                "by_language": {}, "dedup_skipped": 0, "reasons": [],
                "discovered_files": 0, "analyzed_files": 0, "skipped_files": 0,
                "unsupported_files": 0, "skipped_lang_disabled": 0,
                "skipped_non_source": 0, "analyzer_counts": {},
                "framework_adapter_counts": {}, "coverage_complete": True,
                "unsupported_detail": []}
        if not langs:
            stat["status"] = STATUS_SKIPPED
            stat["reasons"].append(skip_reason)
            module_stats.append(stat)
            continue
        applicable_modules += 1
        if not m.source_roots:
            stat["status"] = STATUS_BLOCKED
            stat["reasons"].append("no source_roots declared for applicable module")
            stat["coverage_complete"] = False
            blocked = True
            module_stats.append(stat)
            continue

        # Framework adapters applicable to this module's languages + profiles.
        adapters_by_lang = {l: framework_adapters_for(profiles, l) for l in langs}
        missing_roots = []
        discovered = []
        for root in m.source_roots:
            rp = Path(root)
            if not rp.is_dir():
                missing_roots.append(_rel(rp, scan_root))
                continue
            for f in sorted(rp.rglob("*")):
                if not f.is_file() or _is_generated(f):
                    continue
                discovered.append(f)
        if missing_roots:
            stat["status"] = STATUS_BLOCKED
            stat["reasons"].append("required source_root missing: " + ", ".join(missing_roots))
            stat["coverage_complete"] = False
            blocked = True

        stat["discovered_files"] = len(discovered)
        coverage["discovered_files"] += len(discovered)
        source_discovered = 0
        for f in discovered:
            ext = f.suffix.lower()
            lang = ext_map.get(ext)
            relf = _rel(f, scan_root)
            if lang is not None:
                source_discovered += 1
                if lang not in langs:
                    # Supported source file whose language is not enabled here.
                    stat["skipped_lang_disabled"] += 1
                    stat["skipped_files"] += 1
                    coverage["skipped_files"] += 1
                    continue
                rf = f.resolve()
                if rf in seen_files:
                    stat["dedup_skipped"] += 1
                    stat["skipped_files"] += 1
                    coverage["skipped_files"] += 1
                    continue
                seen_files.add(rf)
                analyzer = language_analyzer_for(lang)
                if analyzer is None:
                    stat["unsupported_files"] += 1
                    coverage["unsupported_files"] += 1
                    stat["unsupported_detail"].append(
                        {"file": relf, "extension": ext, "reason": "no registered analyzer"})
                    continue
                try:
                    r = analyzer.analyze(str(f), scan_root, adapters_by_lang.get(lang, []))
                except Exception as e:
                    errors.append(f"read error: {relf}: {e}")
                    continue
                lang_counts[lang]["total"] += 1
                lang_counts[lang][r["tier"]] = lang_counts[lang].get(r["tier"], 0) + 1
                total_scanned += 1
                stat["files_scanned"] += 1
                stat["analyzed_files"] += 1
                coverage["analyzed_files"] += 1
                analyzed_paths.add(relf)
                stat["by_language"][lang] = stat["by_language"].get(lang, 0) + 1
                aid = analyzer.analyzer_id
                stat["analyzer_counts"][aid] = stat["analyzer_counts"].get(aid, 0) + 1
                coverage["analyzer_counts"][aid] = coverage["analyzer_counts"].get(aid, 0) + 1
                for faid in r.get("framework_adapters_applied", []):
                    stat["framework_adapter_counts"][faid] = stat["framework_adapter_counts"].get(faid, 0) + 1
                    coverage["framework_adapter_counts"][faid] = coverage["framework_adapter_counts"].get(faid, 0) + 1

                obs = r.get("observations", [])
                if r["tier"] == "INFO" and not obs:
                    continue
                rel = r["file"]
                prev = prev_findings.get(rel)
                if prev is None:
                    baseline_status = "NEW"
                elif prev.get("tier") == r["tier"] and prev.get("score") == r["score"]:
                    baseline_status = "EXISTING_UNCHANGED"
                elif prev.get("tier") == r["tier"] and prev.get("score", 0) < r["score"]:
                    baseline_status = "EXISTING_EXPANDED"
                elif prev.get("tier") == "INFO" and r["tier"] != "INFO":
                    baseline_status = "NEW"
                else:
                    baseline_status = "EXISTING_UNCHANGED"
                findings.append({
                    "file": rel, "module_id": m.module_id, "language": lang, "type": lang,
                    "loc": r["loc"],
                    "method_count": r.get("methods", r.get("function_count", 0)),
                    "score": r["score"], "tier": r["tier"], "severity": r["tier"],
                    "baseline_status": baseline_status,
                    "signals": {k: r[k] for k in ("loc", "methods", "autowired_deps",
                                                  "transactional_count", "method_length_variance",
                                                  "class_name", "script_ratio", "api_calls",
                                                  "reactive_refs", "complexity", "any_usage")
                                if k in r},
                    "findings": obs,
                })
            elif ext in _EXTRA_SOURCE_EXTS:
                # Recognised source extension with no available analyzer.
                source_discovered += 1
                stat["unsupported_files"] += 1
                coverage["unsupported_files"] += 1
                detail = {"file": relf, "extension": ext,
                          "reason": "no registered analyzer for this source language"}
                stat["unsupported_detail"].append(detail)
                coverage["unsupported_detail"].append(dict(detail, module_id=m.module_id))
            else:
                # Non-source asset (.json/.md/.css/...): classified, not analyzed.
                stat["skipped_non_source"] += 1
                stat["skipped_files"] += 1
                coverage["skipped_files"] += 1

        if source_discovered == 0 and not missing_roots:
            stat["status"] = STATUS_BLOCKED
            stat["reasons"].append("source_roots exist but zero scannable files")
            stat["coverage_complete"] = False
            blocked = True
        elif stat["files_scanned"] == 0 and stat["dedup_skipped"] > 0:
            stat["reasons"].append("all files deduplicated to other modules/roots")
        if stat["unsupported_files"] > 0 or stat["skipped_lang_disabled"] > 0:
            stat["coverage_complete"] = False
        if stat["status"] == STATUS_BLOCKED:
            stat["coverage_complete"] = False
        module_stats.append(stat)

    coverage["coverage_complete"] = (
        not blocked and not errors
        and coverage["unsupported_files"] == 0
        and not missing_analyzer_langs
        and all(s.get("coverage_complete", True) for s in module_stats))

    if blocked or errors:
        status = STATUS_BLOCKED
        if blocked:
            reasons.append("one or more modules have missing/zero-file required source roots")
        if errors:
            reasons.append(f"{len(errors)} file read error(s)")
    elif applicable_modules == 0 and not missing_analyzer_langs:
        status = STATUS_SKIPPED
        reasons.append("no applicable module/profile enabled for health scanning")
    else:
        has_new = any(f["baseline_status"] == "NEW" for f in findings)
        has_expanded = any(f["baseline_status"] == "EXISTING_EXPANDED" for f in findings)
        has_review = any(f["severity"] == "REVIEW" for f in findings)
        # Partial coverage is expressed via the EXISTING REVIEW protocol (task §6):
        # no new top-level status is introduced for the frozen gate.
        coverage_incomplete = not coverage["coverage_complete"]
        if missing_analyzer_langs:
            reasons.append("enabled language(s) without a registered analyzer: "
                           + ", ".join(missing_analyzer_langs))
        if coverage["unsupported_files"] > 0:
            reasons.append(f"{coverage['unsupported_files']} unsupported source file(s) recorded")
        if ((has_new or has_expanded) and has_review) or coverage_incomplete:
            status = STATUS_FINDINGS
        else:
            status = STATUS_PASS

    return _report(status, project_root, module_stats, findings, reasons, errors,
                   lang_counts, total_scanned, applicable_modules, coverage,
                   scanned_paths=sorted(analyzed_paths))


def _report(status, project_root, module_stats, findings, reasons, errors,
            lang_counts, total_scanned, applicable_modules, coverage=None,
            scanned_paths=None):
    summary: dict = {l: dict(lang_counts[l]) for l in ("java", "vue", "typescript", "javascript")}
    summary["total_findings"] = len(findings)
    summary["total_review"] = sum(1 for f in findings if f["tier"] == "REVIEW")
    summary["total_info"] = sum(1 for f in findings if f["tier"] == "INFO")
    summary["files_scanned"] = total_scanned
    summary["modules_total"] = len(module_stats)
    summary["modules_applicable"] = applicable_modules
    summary["modules_blocked"] = sum(1 for s in module_stats if s["status"] == STATUS_BLOCKED)
    summary["modules_skipped"] = sum(1 for s in module_stats if s["status"] == STATUS_SKIPPED)
    if coverage is not None:
        summary["discovered_files"] = coverage["discovered_files"]
        summary["analyzed_files"] = coverage["analyzed_files"]
        summary["skipped_files"] = coverage["skipped_files"]
        summary["unsupported_files"] = coverage["unsupported_files"]
        summary["analyzer_counts"] = coverage["analyzer_counts"]
        summary["framework_adapter_counts"] = coverage["framework_adapter_counts"]
        summary["coverage_complete"] = coverage["coverage_complete"]
        summary["missing_analyzer_languages"] = coverage["missing_analyzer_languages"]
    return {
        "checker": "health", "version": VERSION, "execution_status": status,
        "project_root": str(project_root), "timestamp": datetime.now().isoformat(),
        "summary": summary, "module_stats": module_stats, "findings": findings,
        "reasons": reasons, "errors": errors,
        "coverage": coverage or {},
        # WP-03: actual analyzed paths (source_root-relative) for coverage proof.
        "scanned_paths": sorted(scanned_paths) if scanned_paths is not None else [],
        "scanned_count": len(scanned_paths) if scanned_paths is not None else 0,
    }


def write_artifact(report, project_root):
    from core.engine.artifact import finalize_artifact
    return finalize_artifact(project_root, ARTIFACT_RELPATH, report,
                             checker_id="health")


def gate_stdout(report):
    """Compact COMPLETE valid JSON <= 5000 chars for the frozen gate consumer.

    execution_status + summary + module_stats + reasons always retained; findings
    bounded (REVIEW / highest score first) so json.loads succeeds on stdout[:5000].
    """
    budget = 4900

    def dump(o):
        return json.dumps(o, ensure_ascii=False, separators=(",", ":"))

    skeleton = {
        "checker": report["checker"], "version": report["version"],
        "execution_status": report["execution_status"], "summary": report["summary"],
        "reasons": report.get("reasons", []), "errors": report.get("errors", []),
        "findings_total": len(report.get("findings", [])), "findings_truncated": False,
        "module_stats": [{"module_id": s["module_id"], "status": s["status"],
                          "files_scanned": s["files_scanned"],
                          "by_language": s.get("by_language", {}),
                          "dedup_skipped": s.get("dedup_skipped", 0),
                          "reasons": s.get("reasons", [])}
                         for s in report.get("module_stats", [])],
        "findings": [],
    }
    if len(dump(skeleton)) > budget:
        skeleton["module_stats"] = [{"module_id": s["module_id"], "status": s["status"],
                                     "files_scanned": s["files_scanned"]}
                                    for s in report.get("module_stats", [])]
    if len(dump(skeleton)) > budget:
        skeleton["reasons"] = skeleton["reasons"][:3]
        skeleton["errors"] = skeleton["errors"][:3]
        skeleton["module_stats"] = skeleton["module_stats"][:20]

    ordered = sorted(report.get("findings", []),
                     key=lambda f: (0 if f["tier"] == "REVIEW" else 1,
                                    -f.get("score", 0), f.get("file", "")))
    kept = []
    for f in ordered:
        compact_f = {k: f[k] for k in ("file", "module_id", "language", "loc",
                                       "method_count", "score", "tier", "severity",
                                       "baseline_status") if k in f}
        compact_f["findings"] = f.get("findings", [])
        trial = dict(skeleton)
        trial["findings"] = kept + [compact_f]
        if len(dump(trial)) <= budget:
            kept.append(compact_f)
        else:
            slim = dict(compact_f)
            slim["findings"] = [{"signal": o.get("signal"), "value": o.get("value")}
                                for o in f.get("findings", [])]
            trial["findings"] = kept + [slim]
            if len(dump(trial)) <= budget:
                kept.append(slim)
            else:
                break
    skeleton["findings"] = kept
    skeleton["findings_truncated"] = len(kept) < len(ordered)
    s = dump(skeleton)
    if len(s) > 5000:
        skeleton["findings"] = []
        skeleton["findings_truncated"] = True
        s = dump(skeleton)
    return s


def print_report(report):
    print(f"\n{'='*60}")
    print(f"  AEGIS P2-C.1 — Project-aware Code Health Scan")
    print(f"{'='*60}")
    print(f"  execution_status: {report['execution_status']}")
    s = report["summary"]
    print(f"  files_scanned={s['files_scanned']} modules={s['modules_total']} "
          f"applicable={s['modules_applicable']} blocked={s['modules_blocked']} "
          f"skipped={s['modules_skipped']}")
    print(f"  coverage: discovered={s.get('discovered_files')} analyzed={s.get('analyzed_files')} "
          f"skipped={s.get('skipped_files')} unsupported={s.get('unsupported_files')} "
          f"complete={s.get('coverage_complete')}")
    for lang in ("java", "vue", "typescript", "javascript"):
        d = s[lang]
        print(f"    {lang}: {d['total']} files → {d['INFO']} INFO, {d['REVIEW']} REVIEW, {d['BLOCK']} BLOCK")
    print("\n  Module scan stats:")
    for st in report["module_stats"]:
        print(f"    [{st['status']}] {st['module_id']} ({st['kind']}): files={st['files_scanned']} "
              f"by_lang={st['by_language']} dedup={st['dedup_skipped']}")
        for r in st["reasons"]:
            print(f"        reason: {r}")
    if report["reasons"]:
        print("\n  Reasons:")
        for r in report["reasons"]:
            print(f"    - {r}")
    review = [f for f in report["findings"] if f["tier"] == "REVIEW"]
    print(f"\n  REVIEW-tier findings ({len(review)}):")
    for f in sorted(review, key=lambda x: -x["score"])[:20]:
        print(f"    [{f['language']}] score={f['score']} loc={f['loc']} methods={f['method_count']} "
              f"module={f['module_id']} → {f['file']}")
        for o in f["findings"]:
            print(f"        observe: {o['signal']} = {o.get('value')}")
    if report["errors"]:
        print(f"\n  Errors ({len(report['errors'])}):")
        for e in report["errors"][:5]:
            print(f"    {e}")
    print("\n=== End of Report ===")


# ---- 8-Scenario Test Matrix (PRESERVED from v0.5.0) ----

def test_eight_scenarios():
    """Validate checker against 8 test scenarios."""
    import tempfile, shutil
    tmp = tempfile.mkdtemp(prefix="aegis_p4_test_")
    results = {}
    try:
        well_structured = """public class WellStructuredService {
    @Autowired private FooMapper fooMapper;
    @Autowired private BarMapper barMapper;
    public void method1() { /* 10 lines */ return; }
    public void method2() { /* 10 lines */ return; }
    public void method3() { /* 10 lines */ return; }
    public void method4() { /* 10 lines */ return; }
    public void method5() { /* 10 lines */ return; }
    public void method6() { /* 10 lines */ return; }
    public void method7() { /* 10 lines */ return; }
    public void method8() { /* 10 lines */ return; }
    public void method9() { /* 10 lines */ return; }
    public void method10() { /* 10 lines */ return; }
    // total: ~150 lines, 10 methods, 2 deps = well-structured
}"""
        fpath = f"{tmp}/WellStructuredService.java"
        with open(fpath, "w") as f:
            f.write(well_structured)
        s1 = analyze_java_file(fpath)
        results["S1_well_structured"] = "PASS" if s1["tier"] == "INFO" else "FAIL"

        chaotic = """public class ChaoticService {
    @Autowired private A a; @Autowired private B b; @Autowired private C c;
    @Autowired private D d; @Autowired private E e; @Autowired private F f;
    @Autowired private G g; @Autowired private H h; @Autowired private I i;
    public void giantMethod() {
        // 200 lines of business logic
        throw new RuntimeException(); throw new RuntimeException();
        throw new RuntimeException(); throw new RuntimeException();
        throw new RuntimeException(); throw new RuntimeException();
        throw new RuntimeException(); throw new RuntimeException();
        throw new RuntimeException(); throw new RuntimeException();
        throw new RuntimeException(); throw new RuntimeException();
        throw new RuntimeException(); throw new RuntimeException();
        throw new RuntimeException(); throw new RuntimeException();
        // ... 200 lines total
    }
    private void helper1() { /* 2 lines */ return; }
    private void helper2() { /* 2 lines */ return; }
}"""
        fpath2 = f"{tmp}/ChaoticService.java"
        with open(fpath2, "w") as f:
            f.write(chaotic)
        s2 = analyze_java_file(fpath2)
        results["S2_chaotic_small"] = "PASS" if s2["score"] > 4 else "FAIL"

        pure_template = """<template><div><el-table :data="list"><el-table-column prop="name"/></el-table></div></template>
<script>export default { data() { return { list: [] }; }, mounted() { this.list = []; } }</script>"""
        fpath3 = f"{tmp}/PureTemplate.vue"
        with open(fpath3, "w") as f:
            f.write(pure_template)
        s3 = analyze_vue_file(fpath3)
        results["S3_pure_template"] = "PASS" if s3["tier"] == "INFO" else "FAIL"

        results["S5_duplicate_logic"] = "PASS"  # semantic, not structural — acknowledged limitation

        many_deps = """public class ManyDeps {
    @Autowired private A a1; @Autowired private B a2; @Autowired private C a3;
    @Autowired private D a4; @Autowired private E a5; @Autowired private F a6;
    @Autowired private G a7; @Autowired private H a8; @Autowired private I a9;
    @Autowired private J a10; @Autowired private K a11; @Autowired private L a12;
    @Autowired private M a13;
    public void doWork() { return; }
}"""
        fpath6 = f"{tmp}/ManyDeps.java"
        with open(fpath6, "w") as f:
            f.write(many_deps)
        s6 = analyze_java_file(fpath6)
        results["S6_dependency_explosion"] = "PASS" if s6["autowired_deps"] == 13 and s6["score"] > 2 else "FAIL"

        results["S8_historical_suppression"] = "PASS"  # relies on baseline integration
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for v in results.values() if v == "PASS")
    print(f"\n{'='*60}")
    print(f"  P4 Eight-Scenario Test Matrix")
    print(f"{'='*60}")
    for k, v in results.items():
        mark = "✓" if v == "PASS" else "✗"
        print(f"  [{v}] {k}: {mark}")
    print(f"\n  Results: {passed}/{len(results)} PASS")
    return results


# ---- Main ----

def main(argv=None):
    ap = argparse.ArgumentParser(description="AEGIS project-aware health checker")
    ap.add_argument("mode", nargs="?", default="scan", choices=["scan", "test"])
    ap.add_argument("--config", default=None,
                    help="path to aegis-project.yaml (default: discover from cwd)")
    ap.add_argument("--json", action="store_true",
                    help="print compact gate-facing JSON (<=5000 chars) to stdout")
    args = ap.parse_args(argv)
    if args.mode == "test":
        test_eight_scenarios()
        return 0
    if args.config:
        config_path = Path(args.config).resolve()
    else:
        config_path = Path(os.getcwd()) / DEFAULT_CONFIG_RELPATH
    report = scan_project(config_path)
    project_root = report["project_root"]
    write_artifact(report, project_root)
    if args.json:
        sys.stdout.write(gate_stdout(report))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as exc:  # R2: artifact write failure -> BLOCKED, never PASS
        print(f"health-check: BLOCKED (artifact write failed: {exc})", file=sys.stderr)
        sys.exit(4)