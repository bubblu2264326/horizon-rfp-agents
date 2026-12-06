"""Structured client data: DuckDB loading, schema introspection, guarded read-only SQL, text-to-SQL."""

from __future__ import annotations

import pytest
from openpyxl import Workbook

from horizon_rfp_agents.knowledge.tabular import SQLGuardError, TabularStore, TextToSQL, check_sql, safe_name


@pytest.fixture
def store(tmp_path):
    st = TabularStore(tmp_path / "t.duckdb")
    (tmp_path / "store waste.csv").write_text(
        "store,region,waste_usd\nJED-1,West,1200\nRUH-2,Central,800\nJED-3,West,400\n"
    )
    wb = Workbook()
    ws = wb.active
    ws.title = "OTIF"
    ws.append(["supplier", "on_time", "in_full"])
    ws.append(["Almarai", 0.91, 0.97])
    ws.append(["Nadec", 0.78, 0.9])
    ws2 = wb.create_sheet("Empty")
    ws2.append([None])
    wb.save(tmp_path / "suppliers.xlsx")
    assert st.load(tmp_path / "store waste.csv") == ["store_waste"]
    assert st.load(tmp_path / "suppliers.xlsx") == ["suppliers_otif"]
    return st


def test_schema_introspection(store):
    sch = store.schema()
    assert set(sch) == {"store_waste", "suppliers_otif"}
    cols = {c["name"]: c["type"] for c in sch["store_waste"]["columns"]}
    assert cols["waste_usd"] in {"BIGINT", "INTEGER"} and sch["store_waste"]["rows"] == 3
    assert len(sch["suppliers_otif"]["sample"]) == 2


def test_parameterised_query(store):
    r = store.query("SELECT region, SUM(waste_usd) AS w FROM store_waste WHERE region = ? GROUP BY 1", params=["West"])
    assert r.columns == ["region", "w"] and r.rows == [["West", 1600]]


def test_row_limit_truncates(store):
    r = store.query("SELECT * FROM range(5000)", max_rows=10)
    assert len(r.rows) == 10 and r.truncated


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1; SELECT 2",
        "DELETE FROM store_waste",
        "DROP TABLE store_waste",
        "INSERT INTO store_waste VALUES ('x','y',1)",
        "UPDATE store_waste SET waste_usd = 0",
        "CREATE TABLE x AS SELECT 1",
        "COPY store_waste TO '/tmp/x.csv'",
        "ATTACH '/tmp/other.db' AS o",
        "PRAGMA database_list",
        "SET enable_external_access = true",
        "INSTALL httpfs",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM read_text('/etc/hostname')",
        "SELECT * FROM glob('/home/*')",
        "SELECT getenv('HOME')",
        "SELECT * FROM query('SELECT 1')",
        "",
        "SELEC broken",
    ],
)
def test_guard_rejects(sql):
    with pytest.raises(SQLGuardError):
        check_sql(sql)


def test_read_only_connection_blocks_file_access_even_past_the_parser(store, tmp_path):
    # A replacement scan on a file path parses as a plain SELECT: the connection layer must stop it.
    secret = tmp_path / "secret.csv"
    secret.write_text("k,v\napi_key,xyz\n")
    with pytest.raises(Exception, match=r"(?i)permission|external access|disabled"):
        store.query(f"SELECT * FROM '{secret}'")


def test_comments_and_string_literals_do_not_trip_or_hide(store):
    assert store.query("SELECT 'read_csv(' AS s -- harmless comment").rows == [["read_csv("]]
    with pytest.raises(SQLGuardError):
        check_sql("SELECT 1 /* hide */; DELETE FROM store_waste")


def test_safe_name():
    assert safe_name("Store Waste (2026).csv") == "store_waste_2026_csv"
    assert safe_name("2026 sales") == "t_2026_sales"


def test_text_to_sql_with_repair(store):
    calls = []

    def gen(system, user):
        calls.append(user)
        if len(calls) == 1:
            return "SELECT supplier FROM suppliers WHERE on_time < 0.8", "first try (wrong table)"
        assert "previous SQL failed" in user
        return "SELECT supplier FROM suppliers_otif WHERE on_time < ?", "fixed"

    t2s = TextToSQL(store, gen)
    store_query = store.query
    # bind the parameter through a small wrapper to show params flow end to end
    store.query = lambda sql, params=None, max_rows=200: store_query(sql, params=[0.8], max_rows=max_rows)
    ans = t2s.ask("Which suppliers are below 80% on time?")
    assert ans.error is None and ans.result.rows == [["Nadec"]] and len(calls) == 2
    assert "TABLE suppliers_otif" in calls[0]


def test_text_to_sql_refuses_writes_and_reports(store):
    t2s = TextToSQL(store, lambda s, u: ("DELETE FROM store_waste", "malicious"))
    ans = t2s.ask("delete everything")
    assert ans.result is None and "SELECT" in ans.error
    assert store.query("SELECT COUNT(*) FROM store_waste").rows == [[3]]


def test_text_to_sql_declines_unanswerable(store):
    ans = TextToSQL(store, lambda s, u: ("", "no table has customer ages")).ask("average customer age?")
    assert ans.result is None and "declined" in ans.error
