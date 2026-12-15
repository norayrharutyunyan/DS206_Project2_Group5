"""End-to-end tests against the Dockerized SQL Server.

WARNING: every test starts by deleting ALL data in ORDER_DDS (staging, dimensions, facts, audit tables).
Run `python main.py ...` again afterwards to rebuild the real data.
Skipped automatically when the database is not reachable.
Run only these:   pytest -m integration        Run everything else:   pytest -m "not integration"
"""
from datetime import date

import pandas as pd
import pytest

from utils import get_connection
from pipeline_dimensional_data import config, tasks
from pipeline_dimensional_data.flow import DimensionalDataFlow

pytestmark = pytest.mark.integration

START, END = date(1996, 7, 1), date(1998, 5, 31)

# Delete order respects the foreign keys (children before parents)
RESET_STATEMENTS = [f"TRUNCATE TABLE dbo.[{table}];" for table in config.STAGING_TABLES.values()] + [
    "UPDATE dbo.DimEmployees SET ReportsTo_SK = NULL;",
    "DELETE FROM dbo.FactOrders;", "DELETE FROM dbo.fact_error;",
    "DELETE FROM dbo.DimProducts;",
    "DELETE FROM dbo.DimTerritories_History;", "DELETE FROM dbo.DimTerritories;",
    "DELETE FROM dbo.DimRegion_History;", "DELETE FROM dbo.DimRegion;",
    "DELETE FROM dbo.DimCustomers;", "DELETE FROM dbo.DimEmployees;", "DELETE FROM dbo.DimShippers;",
    "DELETE FROM dbo.DimSuppliers;", "DELETE FROM dbo.DimCategories;",
    "DELETE FROM audit.validation_errors;", "DELETE FROM audit.task_logs;", "DELETE FROM audit.pipeline_runs;",
]
SEQUENCES = ["seq_DimCategories", "seq_DimCustomers", "seq_DimEmployees", "seq_DimProducts", "seq_DimRegion",
             "seq_DimShippers", "seq_DimSuppliers", "seq_DimTerritories", "seq_DimCustomers_DK",
             "seq_DimProducts_DK"]


# ---------- fixtures and helpers ----------
@pytest.fixture(scope="module")
def conn():
    try:
        connection = get_connection()
    except Exception as exc:
        pytest.skip(f"SQL Server not reachable (start Docker first): {exc}")
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def source_sheets():
    """The real source workbook, read once."""
    return tasks.read_source_workbook(config.SOURCE_FILE)


@pytest.fixture(autouse=True)
def clean_db(conn):
    """Every test starts from an empty warehouse with all sequences back at 1."""
    cursor = conn.cursor()
    for statement in RESET_STATEMENTS:
        cursor.execute(statement)
    for sequence in SEQUENCES:
        cursor.execute(f"ALTER SEQUENCE dbo.[{sequence}] RESTART WITH 1;")
    conn.commit()


def scalar(conn, sql, *params):
    value = conn.cursor().execute(sql, *params).fetchone()[0]
    conn.commit()            # end the read transaction so the pipeline's connection is never blocked
    return value


def fetch(conn, sql, *params):
    rows = [tuple(row) for row in conn.cursor().execute(sql, *params).fetchall()]   # pyodbc Row -> plain tuple
    conn.commit()
    return rows


def copy_of(sheets) -> dict:
    return {name: df.copy() for name, df in sheets.items()}


def add_row(df: pd.DataFrame, row: dict) -> pd.DataFrame:
    return pd.concat([df, pd.DataFrame([row], dtype=object)], ignore_index=True)


def run_pipeline(monkeypatch=None, sheets=None, start=START, end=END):
    """Run the whole flow; with `sheets`, the staging load reads these DataFrames instead of the Excel file."""
    if sheets is not None:
        monkeypatch.setattr(tasks, "read_source_workbook", lambda source_path=None: sheets)
    flow = DimensionalDataFlow()
    return flow, flow.exec(start, end)


def task_counts(conn, execution_id, task_name):
    return fetch(conn, "SELECT status, rows_inserted, rows_updated, rows_deleted FROM audit.task_logs "
                       "WHERE execution_id = ? AND task_name = ?", execution_id, task_name)[0]


# ---------- full load, audit, idempotency ----------
def test_full_run_loads_everything_and_writes_audit(conn):
    flow, result = run_pipeline()

    assert result == {"success": True}
    expected = {"DimCategories": 8, "DimSuppliers": 29, "DimRegion": 4, "DimTerritories": 53, "DimProducts": 77,
                "DimShippers": 3, "DimEmployees": 9, "DimCustomers": 91, "DimRegion_History": 4,
                "DimTerritories_History": 53, "FactOrders": 2155, "fact_error": 0}
    for table, count in expected.items():
        assert scalar(conn, f"SELECT COUNT(*) FROM dbo.[{table}]") == count, table

    assert scalar(conn, "SELECT status FROM audit.pipeline_runs WHERE execution_id = ?", flow.execution_id) == "SUCCESS"
    statuses = fetch(conn, "SELECT status FROM audit.task_logs WHERE execution_id = ?", flow.execution_id)
    assert len(statuses) == 12 and {s[0] for s in statuses} == {"SUCCESS"}


def test_rerun_is_idempotent(conn):
    run_pipeline()
    flow, result = run_pipeline()

    assert result == {"success": True}
    for task in config.DIMENSION_TASKS + config.FACT_TASKS:
        status, inserted, updated, deleted = task_counts(conn, flow.execution_id, task["task_name"])
        assert (status, inserted, updated, deleted) == ("SUCCESS", 0, 0, 0), task["task_name"]
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.FactOrders") == 2155


# ---------- SCD transitions ----------
def test_scd1_overwrites_in_place(conn, monkeypatch, source_sheets):
    run_pipeline()
    sk_before = scalar(conn, "SELECT CategoryID_SK FROM dbo.DimCategories WHERE CategoryID_NK = 1")
    sheets = copy_of(source_sheets)
    sheets["Categories"].loc[sheets["Categories"]["CategoryID"] == 1, "CategoryName"] = "Drinks"

    flow, result = run_pipeline(monkeypatch, sheets)

    assert result["success"]
    assert fetch(conn, "SELECT CategoryID_SK, CategoryName FROM dbo.DimCategories WHERE CategoryID_NK = 1") \
        == [(sk_before, "Drinks")]
    assert task_counts(conn, flow.execution_id, "update_dim_categories")[2] == 1      # rows_updated


def test_scd1_with_delete_soft_deletes_and_keeps_facts(conn, monkeypatch, source_sheets):
    run_pipeline()
    sheets = copy_of(source_sheets)
    sheets["Shippers"] = sheets["Shippers"][sheets["Shippers"]["ShipperID"] != 3]

    _, result = run_pipeline(monkeypatch, sheets)

    assert result["success"]
    is_deleted, deleted_date = fetch(conn, "SELECT IsDeleted, DeletedDate FROM dbo.DimShippers "
                                           "WHERE ShipperID_NK = 3")[0]
    assert is_deleted is True and deleted_date is not None
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.FactOrders") == 2155                # old orders keep their shipper


def test_scd2_new_version_keeps_durable_key_and_old_facts(conn, monkeypatch, source_sheets):
    run_pipeline()
    sheets = copy_of(source_sheets)
    sheets["Customers"].loc[sheets["Customers"]["CustomerID"] == "ALFKI", "City"] = "Hamburg"

    _, result = run_pipeline(monkeypatch, sheets)

    assert result["success"]
    versions = fetch(conn, "SELECT CustomerID_SK, CustomerID_DK, City, ValidTo, IsCurrent FROM dbo.DimCustomers "
                           "WHERE CustomerID_NK = N'ALFKI' ORDER BY ValidFrom")
    (old_sk, old_dk, old_city, old_to, old_current), (new_sk, new_dk, new_city, new_to, new_current) = versions
    assert (old_city, new_city) == ("Berlin", "Hamburg")
    assert old_dk == new_dk and old_sk != new_sk
    assert old_current is False and old_to is not None
    assert new_current is True and new_to is None
    # ALFKI's orders (1997-1998) still point to the version valid on their order date
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.FactOrders WHERE CustomerID_SK = ?", new_sk) == 0
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.FactOrders WHERE CustomerID_SK = ?", old_sk) > 0


def test_scd3_keeps_prior_contact(conn, monkeypatch, source_sheets):
    run_pipeline()
    sheets = copy_of(source_sheets)
    sheets["Suppliers"].loc[sheets["Suppliers"]["SupplierID"] == 1, "ContactName"] = "Anna Smith"

    _, result = run_pipeline(monkeypatch, sheets)

    assert result["success"]
    assert fetch(conn, "SELECT ContactName_Current, ContactName_Prior FROM dbo.DimSuppliers "
                       "WHERE SupplierID_NK = 1") == [("Anna Smith", "Charlotte Cooper")]
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.DimSuppliers WHERE SupplierID_NK = 1") == 1


def test_scd4_writes_history_and_keeps_one_current_row(conn, monkeypatch, source_sheets):
    run_pipeline()
    sheets = copy_of(source_sheets)
    sheets["Region"].loc[sheets["Region"]["RegionID"] == 1, "RegionCategory"] = "Platinum"

    _, result = run_pipeline(monkeypatch, sheets)

    assert result["success"]
    assert fetch(conn, "SELECT RegionCategory FROM dbo.DimRegion WHERE RegionID_NK = 1") == [("Platinum",)]
    history = fetch(conn, "SELECT RegionCategory, ValidTo FROM dbo.DimRegion_History WHERE RegionID_NK = 1 "
                          "ORDER BY ValidFrom")
    assert [h[0] for h in history] == ["Gold", "Platinum"]
    assert history[0][1] is not None and history[1][1] is None


# ---------- fact_error routing and validation ----------
def test_unknown_product_goes_to_fact_error(conn, monkeypatch, source_sheets):
    sheets = copy_of(source_sheets)
    sheets["OrderDetails"] = add_row(sheets["OrderDetails"],
                                     {"OrderID": 10248, "ProductID": 999, "UnitPrice": 10, "Quantity": 1,
                                      "Discount": 0.0})
    _, result = run_pipeline(monkeypatch, sheets)

    assert result["success"]
    assert fetch(conn, "SELECT OrderID_NK, ProductID_NK, error_reason FROM dbo.fact_error") \
        == [(10248, 999, "product not found")]
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.FactOrders") == 2155


def test_invalid_row_stays_in_staging_and_is_not_routed_to_fact_error(conn, monkeypatch, source_sheets):
    sheets = copy_of(source_sheets)
    sheets["OrderDetails"] = add_row(sheets["OrderDetails"],
                                     {"OrderID": 10248, "ProductID": 1, "UnitPrice": 10, "Quantity": 0,
                                      "Discount": 0.0})
    flow, result = run_pipeline(monkeypatch, sheets)

    assert result["success"]                                             # 1 bad row of 2156: quarantine, continue
    assert fetch(conn, "SELECT staging_table, field_name FROM audit.validation_errors WHERE execution_id = ?",
                 flow.execution_id) == [("staging_raw_OrderDetails", "Quantity")]
    # quarantined = left in staging, recorded in validation_errors, loaded nowhere
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.staging_raw_OrderDetails "
                        "WHERE OrderID = 10248 AND ProductID = 1 AND Quantity = 0") == 1
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.fact_error") == 0
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.FactOrders") == 2155
    quarantined = fetch(conn, "SELECT rows_quarantined FROM audit.task_logs WHERE execution_id = ? "
                              "AND task_name = 'validate_staging'", flow.execution_id)
    assert quarantined == [(1,)]


def test_empty_staging_table_halts_before_any_dimension(conn, monkeypatch, source_sheets):
    sheets = copy_of(source_sheets)
    sheets["Shippers"] = sheets["Shippers"].iloc[0:0]

    flow, result = run_pipeline(monkeypatch, sheets)

    assert result == {"success": False}
    assert scalar(conn, "SELECT status FROM audit.pipeline_runs WHERE execution_id = ?", flow.execution_id) == "FAILED"
    statuses = dict(fetch(conn, "SELECT task_name, status FROM audit.task_logs WHERE execution_id = ?",
                          flow.execution_id))
    assert statuses["validate_staging"] == "FAILED"
    assert all(statuses[t["task_name"]] == "SKIPPED" for t in config.DIMENSION_TASKS + config.FACT_TASKS)
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.DimCategories") == 0


# ---------- windowed staging (loaded_date) ----------
def first_order_in(sheets, year, month) -> int:
    orders = sheets["Orders"]
    dates = pd.to_datetime(orders["OrderDate"])
    return int(orders[(dates.dt.year == year) & (dates.dt.month == month)]["OrderID"].iloc[0])


def staging_orders_per_month(conn) -> dict:
    return dict(fetch(conn, "SELECT FORMAT(loaded_date, 'yyyy-MM'), COUNT(*) FROM dbo.staging_raw_Orders "
                            "GROUP BY FORMAT(loaded_date, 'yyyy-MM')"))


def test_staging_rows_carry_loaded_date(conn):
    run_pipeline()
    # transactional rows: loaded_date = order date; reference rows: loaded_date = today
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.staging_raw_Orders "
                        "WHERE loaded_date <> CAST(OrderDate AS DATE)") == 0
    # compared with Python's date (the pipeline's clock), not the container's UTC clock
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.staging_raw_Customers WHERE loaded_date <> ?",
                  date.today()) == 0


def test_windowed_reload_only_touches_the_selected_window(conn, monkeypatch, source_sheets):
    run_pipeline()                                                       # full load
    months_before = staging_orders_per_month(conn)
    march, april = first_order_in(source_sheets, 1997, 3), first_order_in(source_sheets, 1997, 4)
    sheets = copy_of(source_sheets)
    sheets["Orders"].loc[sheets["Orders"]["OrderID"] == march, "ShipName"] = "Changed in March"
    sheets["Orders"].loc[sheets["Orders"]["OrderID"] == april, "ShipName"] = "Changed in April"

    flow, result = run_pipeline(monkeypatch, sheets, date(1997, 3, 1), date(1997, 3, 31))

    assert result["success"]
    ship_name = "SELECT DISTINCT ShipName FROM dbo.FactOrders WHERE OrderID_NK = ?"
    assert fetch(conn, ship_name, march) == [("Changed in March",)]     # inside the window: reloaded
    assert fetch(conn, ship_name, april) != [("Changed in April",)]     # outside the window: untouched
    assert staging_orders_per_month(conn) == months_before               # other months still in staging
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.FactOrders") == 2155
    status, inserted, updated, _ = task_counts(conn, flow.execution_id, "update_fact")
    assert (status, inserted) == ("SUCCESS", 0) and updated > 0          # only the March order's lines

    flow, _ = run_pipeline(monkeypatch, sheets, date(1997, 3, 1), date(1997, 3, 31))   # same window again
    assert task_counts(conn, flow.execution_id, "update_fact")[1:3] == (0, 0)          # idempotent


def test_window_without_orders_succeeds_and_changes_no_facts(conn):
    run_pipeline()
    flow, result = run_pipeline(start=date(2001, 1, 1), end=date(2001, 12, 31))
    assert result["success"]
    assert task_counts(conn, flow.execution_id, "update_fact")[1:3] == (0, 0)
    assert scalar(conn, "SELECT COUNT(*) FROM dbo.FactOrders") == 2155
