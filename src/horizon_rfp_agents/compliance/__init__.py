"""Compliance layer: data classification, PII/secret redaction, tamper-evident audit log, AI register and
the human-in-the-loop release gate. See docs/compliance.md.

Import submodules directly (`compliance.redaction`, `compliance.audit`, ...); this package init stays
empty to avoid import cycles with `gateway.policy`.
"""
