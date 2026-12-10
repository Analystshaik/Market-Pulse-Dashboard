"""Validate and carry an explicitly empty TLT research export."""

from datetime import date, timedelta
import json
from math import isfinite

META = "mv_tlt_research_export_meta"
REASON = "NO_QUALIFYING_WEEKLY_ETFS"
SECTORS = set("XLC XLY XLP XLE XLF XLV XLI XLB XLRE XLK XLU".split())


def week_end(value):
    raw = str(value).strip()
    if len(raw) == 8 and raw.isdecimal():
        raw = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    session = date.fromisoformat(raw[:10])
    return session + timedelta(days=4 - session.weekday())


def number(value):
    try:
        value = float(value)
    except (ValueError, TypeError):
        return None
    return value if isfinite(value) else None


def validate_empty_universe(con, config, session=None):
    settings = {
        key: number(config.get(key))
        for key in ("min_relationship_score", "min_corr_52w")
    }
    score_floor = settings["min_relationship_score"]
    corr_floor = settings["min_corr_52w"]
    if score_floor is None or corr_floor is None or not -1 <= corr_floor <= 1:
        raise RuntimeError("Empty TLT universe requires the configured ETF score and correlation thresholds")

    cursor = con.execute(
        "SELECT asof_date, ticker, relationship_type, relationship_score, corr_52w "
        "FROM mv_tlt_etf_relationship_week"
    )
    fields = [field[0] for field in cursor.description]
    records = [dict(zip(fields, row)) for row in cursor]
    symbols = {str(row.get("ticker") or "").strip().upper() for row in records}
    if symbols != SECTORS or len(records) != len(SECTORS):
        raise RuntimeError("Empty TLT universe requires one relationship row for each of the 11 SPDR sectors")
    if session is None:
        status = con.execute(
            "SELECT reference_asof FROM mv_actionable_dashboard_daily "
            "WHERE reference='TLT' AND row_type='STATUS'"
        ).fetchall()
        if len(status) != 1:
            raise RuntimeError("Expected one Daily TLT STATUS row for an empty research export")
        session = status[0][0]
    dates = {date.fromisoformat(str(row.get("asof_date"))[:10]) for row in records}
    if len(dates) != 1 or week_end(next(iter(dates))) != week_end(session):
        raise RuntimeError("TLT relationship rows and the reference session must cover the same week")
    if con.execute("SELECT COUNT(*) FROM mv_tlt_stock_reversal_leadlag_day").fetchone()[0]:
        raise RuntimeError("TLT universe is empty but the daily lead/lag table still contains rows")

    for row in records:
        score = number(row.get("relationship_score"))
        corr = number(row.get("corr_52w"))
        relationship = str(row.get("relationship_type") or "").strip().upper()
        if score is None or corr is None or not -1 <= corr <= 1 or relationship not in {"POSITIVE_TLT", "INVERSE_TLT", "NEUTRAL"}:
            raise RuntimeError(f"Incomplete TLT ETF relationship data for {row.get('ticker')}")
        if relationship == "POSITIVE_TLT" and score >= score_floor and corr >= corr_floor:
            raise RuntimeError(f"Empty TLT universe contradicts qualifying ETF {row['ticker']}")
    return {"empty_reason": REASON, "relationship_asof": next(iter(dates)).isoformat(),
            "sector_count": len(records), **settings}


def verified_empty_metadata(con):
    present = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (META,),
    ).fetchone()
    if not present:
        return False
    row = con.execute(
        f"SELECT universe_count, qualified_count, stats_json FROM {META} WHERE id=1"
    ).fetchone()
    if row is None or row[:2] != (0, 0):
        return False
    return json.loads(row[2] or "{}").get("empty_reason") == REASON
