"""Ramadan / Eid seasonality for GCC grocery planning, computed from the Hijri calendar (never typed by an LLM).

Dates use the Umm al-Qura calendar (Saudi Arabia's official calendar) through the maintained `hijridate`
package (successor to `hijri-converter`; tables cover 1343-1500 AH, i.e. to 2077 CE).

Caveats to state on any slide that uses these dates:
  * Umm al-Qura is a calculated calendar. The religious start of Ramadan and the Eids is set by moon sighting
    (or national announcements) and can fall one day later (occasionally earlier) than computed, and can differ
    between GCC states (the UAE, Qatar and Kuwait announce their own dates).
  * The ~11-day annual drift is the 354/355-day Hijri year against the 365/366-day Gregorian year.
Planning windows (8 weeks of preparation, 3 weeks of customer stock-up) are planning assumptions taken from
vendor guidance (evidence GCC-20, GCC-23); they are not measured grocery data.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from hijridate import Gregorian, Hijri

PREP_WEEKS = 8  # start Ramadan planning / stock build (GCC-20, GCC-23: 8 weeks; 8-12 for import-heavy chains)
STOCKUP_WEEKS = 3  # household stock-up begins about 2-3 weeks before Ramadan
CAVEAT = (
    "Dates follow the Umm al-Qura calendar; the actual start is fixed by moon sighting and may be one day later "
    "or differ between GCC states."
)


def _g(y: int, m: int, d: int) -> date:
    g = Hijri(y, m, d).to_gregorian()
    return date(g.year, g.month, g.day)


@dataclass(frozen=True)
class IslamicSeason:
    hijri_year: int
    ramadan_start: date  # 1 Ramadan
    ramadan_end: date  # last day of Ramadan (day before 1 Shawwal)
    eid_fitr_start: date  # 1 Shawwal
    eid_fitr_end: date  # 3 Shawwal (core public holiday window; some states give more days)
    eid_adha_start: date  # 10 Dhu al-Hijjah (Eid al-Adha, the Hajj-season feast)
    eid_adha_end: date  # 13 Dhu al-Hijjah (end of the days of Tashreeq)

    @property
    def prep_start(self) -> date:
        return self.ramadan_start - timedelta(weeks=PREP_WEEKS)

    @property
    def stockup_start(self) -> date:
        return self.ramadan_start - timedelta(weeks=STOCKUP_WEEKS)

    @property
    def ramadan_days(self) -> int:
        return (self.ramadan_end - self.ramadan_start).days + 1


def season(hijri_year: int) -> IslamicSeason:
    """Season whose Ramadan belongs to `hijri_year` (Eid al-Fitr follows; Eid al-Adha is ~10 weeks after Ramadan)."""
    fitr = _g(hijri_year, 10, 1)
    return IslamicSeason(
        hijri_year=hijri_year,
        ramadan_start=_g(hijri_year, 9, 1),
        ramadan_end=fitr - timedelta(days=1),
        eid_fitr_start=fitr,
        eid_fitr_end=fitr + timedelta(days=2),
        eid_adha_start=_g(hijri_year, 12, 10),
        eid_adha_end=_g(hijri_year, 12, 13),
    )


def seasons_from(start: date | None = None, years: int = 3) -> list[IslamicSeason]:
    """Seasons whose Ramadan starts on/after `start`, covering the next `years` Hijri years (at least 3)."""
    start = start or date.today()
    hy = Gregorian.fromdate(start).to_hijri().year
    out = [s for s in (season(y) for y in range(hy, hy + years + 2)) if s.ramadan_start >= start]
    return out[:years]


def ramadan_start(gregorian_year: int) -> date:
    """Start of the Ramadan that begins in `gregorian_year` (a Gregorian year holds one, rarely two, around 2030)."""
    hy = Gregorian(gregorian_year, 6, 1).to_hijri().year
    for y in (hy - 1, hy, hy + 1):
        d = _g(y, 9, 1)
        if d.year == gregorian_year:
            return d
    raise ValueError(f"no Ramadan start in {gregorian_year}")


def _same_day_next_year(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 Feb
        return date(d.year + 1, 3, 1)


def annual_drift_days(from_start: date) -> int:
    """How many days earlier the next Ramadan falls, as calendar days (typically 10-12).

    `from_start` is a Ramadan start date; the next Ramadan is the following Hijri year's."""
    hy = Gregorian.fromdate(from_start).to_hijri().year
    nxt = season(hy + 1).ramadan_start
    return (_same_day_next_year(from_start) - nxt).days


def _fmt(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def seasonality_facts(today: date | None = None, years: int = 3) -> list[dict]:
    """Facts for the agents/deck: [{key, value, display, description}] - all computed, with the caveat appended."""
    today = today or date.today()
    facts: list[dict] = []
    for s in seasons_from(today, years):
        y = s.ramadan_start.year
        facts += [
            {
                "key": f"season.ramadan_{y}.start",
                "value": s.ramadan_start.isoformat(),
                "display": _fmt(s.ramadan_start),
                "description": f"Ramadan {y} ({s.hijri_year} AH) is expected to start about {_fmt(s.ramadan_start)} "
                f"and end "
                f"{_fmt(s.ramadan_end)} ({s.ramadan_days} days). {CAVEAT}",
            },
            {
                "key": f"season.ramadan_{y}.prep_start",
                "value": s.prep_start.isoformat(),
                "display": _fmt(s.prep_start),
                "description": f"Plan Ramadan {y} stock from about {_fmt(s.prep_start)} ({PREP_WEEKS} weeks before); "
                f"customer stock-up starts about {_fmt(s.stockup_start)} ({STOCKUP_WEEKS} weeks before).",
            },
            {
                "key": f"season.eid_fitr_{y}",
                "value": s.eid_fitr_start.isoformat(),
                "display": f"{_fmt(s.eid_fitr_start)} to {_fmt(s.eid_fitr_end)}",
                "description": f"Eid al-Fitr {y} is expected {_fmt(s.eid_fitr_start)} to {_fmt(s.eid_fitr_end)}.",
            },
            {
                "key": f"season.eid_adha_{s.eid_adha_start.year}",
                "value": s.eid_adha_start.isoformat(),
                "display": f"{_fmt(s.eid_adha_start)} to {_fmt(s.eid_adha_end)}",
                "description": f"Eid al-Adha is expected {_fmt(s.eid_adha_start)} to {_fmt(s.eid_adha_end)} "
                "(Hajj season).",
            },
        ]
    ss = seasons_from(today, years)
    drifts = [annual_drift_days(x.ramadan_start) for x in ss]
    if drifts:
        avg = round(sum(drifts) / len(drifts))
        facts.append(
            {
                "key": "season.ramadan_drift_days",
                "value": avg,
                "display": f"about {avg} days",
                "description": f"Ramadan falls about {avg} days earlier on the Gregorian calendar each year "
                "(354/355-day "
                "Hijri year vs 365/366), so year-over-year Gregorian seasonal models misplace it.",
            }
        )
    return facts
