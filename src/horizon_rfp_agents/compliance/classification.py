"""Data classification.

Four ordered classes, modelled on the NDMO (Saudi National Data Management Office) style of "classify first,
then decide where data may go":

    public < internal < confidential < personal

`personal` is placed on top because it is the class that triggers the PDPL cross-border rules in Saudi
Arabia, the UAE and Oman: the routing policy treats it as the most restrictive class. A confidential
document that also contains personal data is `personal`.

Every input and artefact is classified at ingest, and the class travels with each prompt so the router
can refuse a model endpoint that is not cleared for it.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import IntEnum


class DataClass(IntEnum):
    PUBLIC = 0
    INTERNAL = 1
    CONFIDENTIAL = 2
    PERSONAL = 3

    @property
    def label(self) -> str:
        return self.name.lower()

    @classmethod
    def parse(cls, value: str | DataClass | None, default: DataClass | None = None) -> DataClass:
        if isinstance(value, DataClass):
            return value
        if value is None or value == "":
            if default is None:
                raise ValueError("data class is required")
            return default
        try:
            return cls[str(value).strip().upper()]
        except KeyError as e:
            raise ValueError(f"unknown data class {value!r}; expected one of {[c.label for c in cls]}") from e

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return self.label


# Default class per kind of input or artefact. The RFP and anything the client uploads is confidential by
# default (commercial terms, store KPIs, supplier data); the curated evidence pack is public material.
SOURCE_DEFAULTS: dict[str, DataClass] = {
    "rfp": DataClass.CONFIDENTIAL,
    "client_upload": DataClass.CONFIDENTIAL,
    "revision_request": DataClass.CONFIDENTIAL,
    "business_case": DataClass.CONFIDENTIAL,  # derived from client figures
    "evidence": DataClass.PUBLIC,
    "public_web": DataClass.PUBLIC,
    "benchmark": DataClass.PUBLIC,
    "generated": DataClass.INTERNAL,  # model output about the client is at least internal
    "prompt_template": DataClass.PUBLIC,
    "customer_extract": DataClass.PERSONAL,  # loyalty / CRM / employee extracts
}


def classify_source(kind: str, override: str | DataClass | None = None) -> DataClass:
    """Class of one input. Unknown kinds are treated as confidential (fail closed)."""
    if override is not None:
        return DataClass.parse(override)
    return SOURCE_DEFAULTS.get(kind, DataClass.CONFIDENTIAL)


def highest(classes: Iterable[DataClass], default: DataClass = DataClass.PUBLIC) -> DataClass:
    """A prompt built from several inputs carries the highest class among them."""
    out = default
    for c in classes:
        out = max(out, c)
    return out


def effective_class(base: DataClass, residual_pii: int) -> DataClass:
    """Class of the payload actually sent: any personal data left in it after redaction makes it personal."""
    return DataClass.PERSONAL if residual_pii > 0 else base
