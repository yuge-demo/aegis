"""Recognize the small read-only JavaScript harness used for source assertions.

No repository JavaScript is executed. Unknown statements, binding changes and
unverified source fall back to ordinary risk scanning. This is deliberately not
a parser for general JavaScript tests.
"""

import re
from typing import Dict, Optional, Tuple

TEST_SCRIPT_PATH = re.compile(r"(?:^|/)scripts/test-[^/]+\.js$")
_ID = r"[a-zA-Z_$][\w$]*"
_STRING = r"""(?:"(?:\\[^\r\n]|[^"\\\r\n])*"|'(?:\\[^\r\n]|[^'\\\r\n])*')"""
_TEMPLATE = rf"\x60(?:\\[^\r\n]|\$\{{{_ID}\}}|[^\x60\\$\r\n]|\$(?!\{{))*\x60"
_TEXT = rf"(?:{_STRING}|{_TEMPLATE})"
_REGEX = r"/(?![*/])(?:\\[^\r\n]|\[(?:\\[^\r\n]|[^\\\]\r\n])*\]|[^/\\\[\r\n])+/[dgimsuvy]*"
_MATCH = rf"{_ID}\.match\(\s*(?:{_REGEX}|new\s+RegExp\(\s*{_TEXT}\s*\))\s*\)"
_EXPR = rf"(?:{_MATCH}(?:\?\.\[\d+\])?|{_ID}(?:\[\d+\])?|{_TEXT}|{_REGEX})(?:\s*\|\|\s*{_STRING})?"
_SQL = re.compile(r"\b(?:CREATE\s+TABLE)\b", re.I)
_ANNOTATION = re.compile(
    r"@(?:PreAuthorize|Secured|RequestMapping|GetMapping|PostMapping|PutMapping|DeleteMapping|"
    r"PatchMapping|PathVariable|RequestParam|RequestBody)\b|\b(?:hasRole|hasAuthority)\b",
    re.I,
)
_TRIVIA = re.compile(r"(?:\s+|//[^\r\n]*)*")


def _statement(pattern: str) -> re.Pattern:
    return re.compile(rf"(?:{pattern})[ \t]*;?[ \t]*(?=\r?$)", re.MULTILINE)


_IMPORT = _statement(r"const\s+(?P<module>fs|path|assert)\s*=\s*require\(['\"](?P=module)['\"]\)")
_READER = _statement(
    rf"function\s+read\(file\)\s*\{{\s*if\s*\(!fs\.existsSync\(file\)\)\s*\{{\s*"
    rf"throw new Error\({_TEXT}\)\s*\}}\s*return fs\.readFileSync\(file,\s*['\"]utf8['\"]\)\s*\}}"
)
_HELPERS = {
    name: _statement(
        rf"function\s+{name}\(source,\s*{arg},\s*message\)\s*\{{\s*"
        rf"if\s*\({condition}\)\s*\{{\s*throw new Error\(message\)\s*\}}\s*\}}"
    )
    for name, arg, condition in (
        ("assertIncludes", "fragment", r"!source\.includes\(fragment\)"),
        ("assertNotIncludes", "fragment", r"source\.includes\(fragment\)"),
        ("assertMatches", "pattern", r"!pattern\.test\(source\)"),
    )
}
_ASSERT = _statement(
    rf"(?P<assertion>assertIncludes|assertNotIncludes|assertMatches|assert\.match)"
    rf"\s*\(\s*(?P<source>{_EXPR})\s*,\s*(?P<expected>{_EXPR})\s*,\s*{_TEXT}\s*\)"
)
_PATH = _statement(
    rf"const\s+(?P<name>{_ID})\s*=\s*path\.resolve\("
    rf"\s*{_ID}(?:\s*,\s*{_STRING})+\s*\)"
)
_READ = _statement(rf"const\s+(?P<name>{_ID})\s*=\s*read\({_ID}\)")
_MATCH_CONST = _statement(rf"const\s+(?P<name>{_ID})\s*=\s*{_MATCH}")
_REQUIRE_VALUE = _statement(rf"if\s*\(!{_ID}\)\s*\{{\s*throw new Error\({_TEXT}\)\s*\}}")
_LOG = _statement(rf"console\.log\({_TEXT}\)")
_PAIR = rf"\[\s*{_STRING}\s*,\s*{_STRING}\s*\]"
_ARRAY_ITEM = rf"(?:{_STRING}|{_PAIR})"
_LOOP = _statement(
    rf"for\s*\(const\s+(?P<names>{_ID}|\[\s*{_ID}\s*,\s*{_ID}\s*\])\s+of\s+"
    rf"\[\s*{_ARRAY_ITEM}(?:\s*,\s*{_ARRAY_ITEM})*\s*\]\s*\)\s*\{{"
)
_CLOSE_LOOP = _statement(r"\}")
_RESERVED = {"__dirname", "console", "require", "Error", "RegExp", "read", "fs", "path", "assert", *_HELPERS}


def verified_expectations(source: str, *, removed: bool) -> Optional[Dict[int, Tuple[str, str]]]:
    """Map source line numbers to original/filtered text for verified literals."""
    imports: set = set()
    helpers: set = set()
    bindings: set = set()
    read_values: set = set()
    loop_bindings: set = set()
    replacements: Dict[int, Tuple[str, str]] = {}
    if any(marker in source for marker in ("\r", "\u2028", "\u2029")) or len(source) > 100_000:
        return None
    lines = source.split("\n")
    offset = 0
    while True:
        offset = _TRIVIA.match(source, offset).end()
        if offset == len(source):
            return replacements if not loop_bindings else None

        if loop_bindings and (match := _CLOSE_LOOP.match(source, offset)):
            loop_bindings.clear()
        elif match := _ASSERT.match(source, offset):
            assertion = match["assertion"]
            if assertion not in helpers and not (assertion == "assert.match" and "assert" in imports):
                return None
            value = match["expected"]
            if match["source"] in read_values and re.fullmatch(rf"(?:{_STRING}|{_REGEX})", value):
                filtered = _ANNOTATION.sub(lambda m: " " * len(m[0]), value) if value[1:2] == "@" else value
                if removed:
                    filtered = _SQL.sub(lambda m: " " * len(m[0]), filtered)
                if filtered != value:
                    start = match.start("expected")
                    index = source.count("\n", 0, start)
                    column = start - (source.rfind("\n", 0, start) + 1)
                    line = lines[index]
                    replacements[index + 1] = (line, line[:column] + filtered + line[column + len(value):])
        elif loop_bindings:
            return None
        elif match := _IMPORT.match(source, offset):
            if match["module"] in imports:
                return None
            imports.add(match["module"])
        elif "fs" in imports and (match := _READER.match(source, offset)):
            if "read" in helpers:
                return None
            helpers.add("read")
        elif matched_helper := next(((name, m) for name, pattern in _HELPERS.items()
                                     if (m := pattern.match(source, offset))), None):
            helper, match = matched_helper
            if helper in helpers:
                return None
            helpers.add(helper)
        elif (match := _PATH.match(source, offset)) or (match := _READ.match(source, offset)) \
                or (match := _MATCH_CONST.match(source, offset)):
            name = match["name"]
            if name in bindings or name in _RESERVED:
                return None
            bindings.add(name)
            if match.re is _READ:
                if "read" not in helpers:
                    return None
                read_values.add(name)
            if match.re is _PATH and "path" not in imports:
                return None
        elif match := _LOOP.match(source, offset):
            loop_bindings = set(re.findall(_ID, match["names"]))
            if loop_bindings & (_RESERVED | bindings):
                return None
        else:
            match = _REQUIRE_VALUE.match(source, offset) or _LOG.match(source, offset)
            if not match:
                return None
        offset = match.end()
