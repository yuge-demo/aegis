# AEGIS v1.0.0

**AI Engineering Governance System** (AEGIS) — a lightweight, file-based governance system that constrains AI coding agents through enforceable rules, automated checkers, and Git hooks.

## What It Does

AEGIS sits alongside your codebase and ensures every AI agent follows the same engineering standards:

- **37 rules** covering architecture, data integrity, error handling, security, testing, and delivery
- **6 automated checkers** that run at Git commit time and in CI
- **Gate classification** (PASS/REVIEW/BLOCK) that prevents bad commits
- **Project profiles** for Java/Spring and Vue/TypeScript stacks
- **Task Context + Development Trace** workflows for auditable agent activity

## Quick Start

1. Copy `AGENTS.md` to your project root
2. Copy the `governance/`, `standards/`, `policies/`, `workflows/`, and `scripts/` directories to `.aegis/`
3. Copy `templates/hooks/pre-commit` to `scripts/hooks/pre-commit`
4. Copy `templates/ci/run.sh` to `scripts/ci/run.sh`
5. Customize `templates/project/` files for your project
6. Run `python3 .aegis/scripts/gate-check.py pre-commit` to verify

See [INSTALLATION.md](INSTALLATION.md) for detailed steps.

## Structure

```
.aegis/
├── governance/          # Rules registry, lifecycle & maturity models
│   └── profiles/        # Technology stack profiles (Java, Vue)
├── standards/           # EQ-01~16, UER-01~16 engineering standards
├── policies/            # Architecture rules, evidence, risk tiering
├── workflows/           # Task context, change execution, development trace
├── scripts/             # 6 checker scripts + trace generator
└── PROJECT.md           # Project-specific governance entry
scripts/
├── hooks/pre-commit     # Git hook (gitleaks + compile + AEGIS gate)
└── ci/run.sh            # CI pipeline with full checker matrix
```

## Rules

| Category | Count | Scope |
|----------|-------|-------|
| EQ (Engineering Quality) | 16 | Implementation discipline, errors, testing, debt |
| UER (Universal Engineering Rules) | 16 | Security, API, compatibility, lifecycle |
| ARCH (Architecture) | 3 | Cross-module dependencies, behavior regression |
| Policy | 2 | Documentation evolution, planning |

## Checkers

| Checker | Phase | What It Detects |
|---------|-------|----------------|
| arch-check.py | P2 | Cross-module dependency violations |
| baseline-check.py | P3-B | Unregistered changes to project baseline |
| asset-check.py | P3-A | File deletion that breaks references |
| mapper-check.py | P3-C | MyBatis XML structural issues (151 XML patterns) |
| health-check.py | P4 | Code complexity and health (766 Java + 193 Vue files) |
| gate-check.py | All | Orchestrates all checkers, classifies gate |

## Requirements

- Python 3.9+
- Git 2.30+
- Project-specific: Java/Maven or Node.js (depending on your stack)

## Provenance

Extracted from [zichan-0324](https://gitee.com/adees_undefined/zichan-0324) monorepo at commit `ef4070a9` (AEGIS v1.0.0 tag).

See [PROVENANCE.md](PROVENANCE.md) for full extraction history and release audit records.

## License

This is an internal engineering tool. No open-source license is implied — treat as proprietary.

---

*AEGIS v1.0.0 — Released 2026-11-21. 20 stress test tasks, 8/8 fault injection scenarios detected.*