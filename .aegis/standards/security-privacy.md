# Security and Privacy Engineering Standards

- Identify assets, trust boundaries, threat actors and abuse cases for material security-sensitive changes.
- Apply least privilege; authorize server-side; deny by default for protected resources.
- Test tenant/project/owner isolation and audit sensitive administrative actions.
- Never commit secrets or place them in prompts, docs, logs or screenshots. Use approved secret stores and secret scanning.
- Validate untrusted input at boundaries; use parameterized database operations; encode output by context.
- Minimize personal data collection; define retention/deletion; mask or synthesize test data.
- Review dependencies for provenance, maintenance, license and known vulnerabilities.
- Use static analysis, dependency scanning, secret scanning and authorization tests as appropriate.
- Scanner passing does not prove a system is secure.
- Record accepted risks with owner, rationale and review date.
- For incidents preserve evidence, contain, rotate credentials, assess impact, recover, verify and document root cause.
