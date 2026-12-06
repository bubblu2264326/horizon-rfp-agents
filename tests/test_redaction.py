"""PII / secret redaction: detection, checksums, reversible tokenisation, byte-identity of clean text."""

import json

import pytest

from horizon_rfp_agents.compliance.redaction import Redactor, Vault, iban_ok, luhn_ok
from horizon_rfp_agents.config import DATA

R = Redactor()


def kinds(text: str) -> dict[str, int]:
    return R.scan(text)


@pytest.mark.parametrize(
    "text,kind",
    [
        ("mail fatima.alharbi@horizon-retail.sa today", "EMAIL"),
        ("call +966 50 123 4567", "PHONE"),
        ("call 00966501234567", "PHONE"),
        ("mobile 050 123 4567", "PHONE"),
        ("UAE office +971-4-123-4567", "PHONE"),
        ("Doha +974 5512 3456", "PHONE"),
        ("national id 1087654321", "SA_NATIONAL_ID"),
        ("Emirates ID 784-1990-1234567-6", "AE_EMIRATES_ID"),
        ("Emirates ID 784199012345676", "AE_EMIRATES_ID"),
        ("IBAN SA03 8000 0000 6080 1016 7519", "IBAN"),
        ("IBAN AE070331234567890123456", "IBAN"),
        ("card 4111 1111 1111 1111 exp 12/29", "CARD"),
        ("key sk-proj-abcdefghijklmnopqrstuvwxyz012345", "SECRET"),
        ("google AIzaSyA1234567890abcdefghijklmnopqrstuv", "SECRET"),
        ("aws AKIAIOSFODNN7EXAMPLE", "SECRET"),
        ("met Dr. Ahmed Al-Harbi yesterday", "PERSON"),
        ("H.E. Sheikh Mohammed bin Rashid", "PERSON"),
        ("Contact: Sara Al Mansoori", "PERSON"),
        ("اجتمع الدكتور أحمد الحربي مع الفريق", "PERSON"),
    ],
)
def test_detects_gcc_identifiers(text, kind):
    assert kind in kinds(text), kinds(text)


@pytest.mark.parametrize(
    "text",
    [
        "revenue $500,000,000 across 150 stores and 4 DCs",
        "forecast accuracy 65% -> 85% by FY2027; OSA 88% -> 97%",
        "national id 1087654322",  # fails Luhn
        "IBAN SA03 8000 0000 6080 1016 7518",  # fails mod-97
        "card 4111 1111 1111 1112",  # fails Luhn
        "invest at most $8M (C-01); payback < 24 months; R-07 Ramadan uplift 1.5-3x",
        "Doctor visits rise in summer; mr lowercase is not an honorific",
    ],
)
def test_no_false_positives_on_business_text(text):
    assert kinds(text) == {}


def test_checksums():
    assert luhn_ok("4111111111111111") and not luhn_ok("4111111111111112")
    assert iban_ok("SA0380000000608010167519") and not iban_ok("SA0380000000608010167518")
    assert not iban_ok("SA038000000060801016751")  # wrong length for SA


def test_clean_text_is_returned_byte_identical():
    text = "Horizon Retail Group: reduce waste from 4.2% to 3.0% within 18 months."
    out, counts = R.redact(text, Vault())
    assert out is text and counts == {}


def test_shipped_rfp_and_evidence_have_no_pii():
    """The recorded cache keys depend on this: the shipped inputs must redact to themselves."""
    for f in [DATA / "rfp" / "horizon.yaml", *sorted((DATA / "evidence").glob("*.yaml"))]:
        text = f.read_text()
        out, counts = R.redact(text, Vault())
        assert out == text, (f.name, counts)


def test_round_trip_and_determinism():
    text = "Email fatima@x.sa or fatima@x.sa, call +966 50 123 4567, IBAN SA0380000000608010167519."
    v1, v2 = Vault(), Vault()
    a, counts = R.redact(text, v1)
    b, _ = R.redact(text, v2)
    assert a == b  # same prompt -> same bytes -> stable cache key
    assert "fatima@x.sa" not in a and "+966" not in a and "SA0380" not in a
    assert a.count("[[EMAIL_1]]") == 2 and counts == {"EMAIL": 2, "PHONE": 1, "IBAN": 1}
    assert v1.restore(a) == text


def test_restore_json_safe_and_secrets_stay_masked():
    v = Vault()
    red, _ = Redactor(names=('Noura "N" Saleh',)).redact('owner Noura "N" Saleh, key sk-abcdefghijklmnopqrstuvwx', v)
    payload = json.dumps({"owner": red})
    restored = json.loads(v.restore(payload, json_safe=True))["owner"]
    assert 'Noura "N" Saleh' in restored
    assert "[[SECRET_1]]" in restored and "sk-" not in restored


def test_disabled_redactor_passes_text_through_but_still_scans():
    r = Redactor(enabled=False)
    text = "mail a@b.co"
    assert r.redact(text, Vault()) == (text, {})
    assert r.scan(text) == {"EMAIL": 1}


def test_tenant_name_list():
    r = Redactor(names=("Khalid Al-Otaibi",))
    out, counts = r.redact("Sponsor: khalid al-otaibi approved", Vault())
    assert counts == {"PERSON": 1} and "khalid" not in out.lower()
