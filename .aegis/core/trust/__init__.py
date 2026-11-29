"""AEGIS WP-05 — Trusted Runner support (runner-side toolkit).

Public surface for the deployable trusted-runner package:

    from core.trust import (
        generate_bundle, attest_bundle, init_protected_ledger,
        write_protected_bundle, build_injection_env, prepare_local_run,
        diagnose, redact_secrets, TrustRunnerError,
    )

This package is the RUNNER side of the F1 trust boundary. It never re-implements
verification: HMAC attestation reuses ``approval_trust.compute_attestation``, the
protected consumption ledger reuses ``approval_trust.ApprovalLedger``, and the
authoritative fail-closed verdict remains ``approval_trust.load_trust_context``.
"""

from .runner import (
    TrustRunnerError,
    LocalRunSetup,
    generate_bundle,
    attest_bundle,
    init_protected_ledger,
    write_protected_bundle,
    build_injection_env,
    prepare_local_run,
    diagnose,
    redact_secrets,
)

__all__ = [
    "TrustRunnerError",
    "LocalRunSetup",
    "generate_bundle",
    "attest_bundle",
    "init_protected_ledger",
    "write_protected_bundle",
    "build_injection_env",
    "prepare_local_run",
    "diagnose",
    "redact_secrets",
]
