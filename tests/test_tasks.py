"""Unit tests for pipeline tasks: the database is replaced by mocks / FakeCursor, no SQL Server needed."""
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pandas as pd
import pyodbc
import pytest

from pipeline_dimensional_data import config, tasks
from tests.conftest import FakeCursor


START, END = date(1997, 3, 1), date(1997, 3, 31)


def one_row_per_sheet() -> dict:
    """A fake workbook: every sheet has one small row; the order (and its line) is inside START..END."""
    sheets = {sheet: pd.DataFrame([{"ID": 1, "Name": "x"}], dtype=object) for sheet in config.STAGING_TABLES}
    sheets["Orders"] = pd.DataFrame([{"OrderID": 1, "OrderDate": datetime(1997, 3, 5)}], dtype=object)
    sheets["OrderDetails"] = pd.DataFrame([{"OrderID": 1, "ProductID": 1}], dtype=object)
    return sheets


# ---------- select_window ----------
def test_select_window_cuts_orders_and_lines_to_the_window_and_stamps_loaded_date():
    sheets = {
        "Orders": pd.DataFrame([{"OrderID": 1, "OrderDate": datetime(1997, 3, 5)},
                                {"OrderID": 2, "OrderDate": datetime(1997, 4, 2)}], dtype=object),
        "OrderDetails": pd.DataFrame([{"OrderID": 1, "ProductID": 1}, {"OrderID": 2, "ProductID": 1},
                                      {"OrderID": 99, "ProductID": 1}], dtype=object),   # 99: order missing
        "Products": pd.DataFrame([{"ProductID": 1}, {"ProductID": 2}], dtype=object),
    }
    selected = tasks.select_window(sheets, START, END)

    assert selected["Orders"]["OrderID"].tolist() == [1]
    assert selected["Orders"]["loaded_date"].tolist() == [date(1997, 3, 5)]
    assert selected["OrderDetails"]["OrderID"].tolist() == [1, 99]
    assert selected["OrderDetails"]["loaded_date"].tolist() == [date(1997, 3, 5), END]   # orphan -> end_date
    assert len(selected["Products"]) == 2                                                # reference: all rows
    assert selected["Products"]["loaded_date"].tolist() == [date.today()] * 2


def test_select_window_empty_window_selects_no_orders():
    selected = tasks.select_window(one_row_per_sheet(), date(2001, 1, 1), date(2001, 12, 31))
    assert selected["Orders"].empty and selected["OrderDetails"].empty


# ---------- reload_staging_table ----------
def test_reload_staging_table_without_window_truncates_then_inserts_all_rows():
    cursor = MagicMock()
    df = pd.DataFrame([{"CategoryID": 1, "CategoryName": "A"}, {"CategoryID": 2, "CategoryName": None}],
                      dtype=object)   # same as read_source_workbook: raw values, None for empty cells

    inserted, deleted = tasks.reload_staging_table(cursor, df, "staging_raw_Categories")

    assert (inserted, deleted) == (2, None)
    assert "TRUNCATE TABLE [dbo].[staging_raw_Categories]" in cursor.execute.call_args.args[0]
    sql, rows = cursor.executemany.call_args.args
    assert sql == "INSERT INTO [dbo].[staging_raw_Categories] ([CategoryID], [CategoryName]) VALUES (?, ?);"
    assert rows == [(1, "A"), (2, None)]


def test_reload_staging_table_with_window_deletes_only_that_window():
    cursor = MagicMock()
    cursor.rowcount = 7
    df = pd.DataFrame([{"OrderID": 1, "loaded_date": date(1997, 3, 5)}], dtype=object)

    inserted, deleted = tasks.reload_staging_table(cursor, df, "staging_raw_Orders", window=(START, END))

    sql, *params = cursor.execute.call_args.args
    assert sql == "DELETE FROM [dbo].[staging_raw_Orders] WHERE loaded_date BETWEEN ? AND ?;"
    assert params == [START, END]
    assert "TRUNCATE" not in sql
    assert (inserted, deleted) == (1, 7)


def test_reload_staging_table_with_empty_sheet_inserts_nothing():
    cursor = MagicMock()
    inserted, _ = tasks.reload_staging_table(cursor, pd.DataFrame(columns=["CategoryID"]), "staging_raw_Categories")
    assert inserted == 0
    cursor.executemany.assert_not_called()


# ---------- task_load_staging ----------
def test_task_load_staging_success_commits_once(mock_conn, fake_logger):
    mock_conn.cursor.return_value.rowcount = 0
    with patch.object(tasks, "read_source_workbook", return_value=one_row_per_sheet()):
        result = tasks.task_load_staging(mock_conn, fake_logger, START, END)
    assert result == {"success": True, "rows_read": 10, "rows_inserted": 10, "rows_deleted": 0}
    mock_conn.commit.assert_called_once()
    mock_conn.rollback.assert_not_called()


def test_task_load_staging_uses_delete_for_windowed_tables_and_truncate_for_the_rest(mock_conn, fake_logger):
    mock_conn.cursor.return_value.rowcount = 0
    with patch.object(tasks, "read_source_workbook", return_value=one_row_per_sheet()):
        tasks.task_load_staging(mock_conn, fake_logger, START, END)
    statements = [c.args[0] for c in mock_conn.cursor.return_value.execute.call_args_list]
    deletes = [s for s in statements if s.startswith("DELETE")]
    truncates = [s for s in statements if s.startswith("TRUNCATE")]
    assert len(deletes) == 2 and all("WHERE loaded_date BETWEEN ? AND ?" in s for s in deletes)
    assert {s.split("[")[2].split("]")[0] for s in deletes} == config.WINDOWED_STAGING_TABLES
    assert len(truncates) == 8


def test_task_load_staging_missing_source_file_fails_without_touching_db(mock_conn, fake_logger, tmp_path):
    result = tasks.task_load_staging(mock_conn, fake_logger, START, END, source_path=tmp_path / "missing.xlsx")
    assert result["success"] is False
    mock_conn.cursor.return_value.execute.assert_not_called()   # no TRUNCATE ran
    mock_conn.rollback.assert_called_once()


def test_task_load_staging_database_error_rolls_back(mock_conn, fake_logger):
    mock_conn.cursor.return_value.executemany.side_effect = pyodbc.Error("42S02", "Invalid object name")
    with patch.object(tasks, "read_source_workbook", return_value=one_row_per_sheet()):
        result = tasks.task_load_staging(mock_conn, fake_logger, START, END)
    assert result["success"] is False
    mock_conn.rollback.assert_called_once()
    mock_conn.commit.assert_not_called()
    fake_logger.error.assert_called_once()


def test_task_load_staging_missing_sheet_fails(mock_conn, fake_logger):
    sheets = one_row_per_sheet()
    del sheets["Orders"]
    with patch.object(tasks, "read_source_workbook", return_value=sheets):
        assert tasks.task_load_staging(mock_conn, fake_logger, START, END)["success"] is False
    mock_conn.rollback.assert_called_once()


# ---------- task_validate_staging ----------
def clean_staging() -> dict:
    """FakeCursor results: one valid row in every staging table."""
    return {
        "staging_raw_Categories": [{"staging_raw_id_sk": 1, "CategoryID": 1, "CategoryName": "A"}],
        "staging_raw_Customers": [{"staging_raw_id_sk": 1, "CustomerID": "ALFKI", "CompanyName": "A"}],
        "staging_raw_Employees": [{"staging_raw_id_sk": 1, "EmployeeID": 1, "LastName": "A", "FirstName": "B",
                                   "BirthDate": None, "HireDate": None, "ReportsTo": None}],
        "staging_raw_OrderDetails": [{"staging_raw_id_sk": 1, "OrderID": 1, "ProductID": 1,
                                      "UnitPrice": Decimal("1"), "Quantity": 1, "Discount": 0.0}],
        "staging_raw_Orders": [{"staging_raw_id_sk": 1, "OrderID": 1, "CustomerID": "ALFKI", "EmployeeID": 1,
                                "OrderDate": pd.Timestamp("1997-01-01").to_pydatetime(), "RequiredDate": None,
                                "ShippedDate": None, "ShipVia": 1, "Freight": Decimal("1"), "TerritoryID": "01581"}],
        "staging_raw_Products": [{"staging_raw_id_sk": 1, "ProductID": 1, "ProductName": "A", "SupplierID": 1,
                                  "CategoryID": 1, "UnitPrice": None, "UnitsInStock": None, "UnitsOnOrder": None,
                                  "ReorderLevel": None, "Discontinued": False}],
        "staging_raw_Region": [{"staging_raw_id_sk": 1, "RegionID": 1, "RegionDescription": "East"}],
        "staging_raw_Shippers": [{"staging_raw_id_sk": 1, "ShipperID": 1, "CompanyName": "A"}],
        "staging_raw_Suppliers": [{"staging_raw_id_sk": 1, "SupplierID": 1, "CompanyName": "A"}],
        "staging_raw_Territories": [{"staging_raw_id_sk": 1, "TerritoryID": "01581",
                                     "TerritoryDescription": "W", "RegionID": 1}],
    }


def conn_with(cursor) -> MagicMock:
    conn = MagicMock()
    conn.cursor.return_value = cursor
    return conn


def test_task_validate_staging_clean_data_succeeds_and_writes_no_errors(fake_logger):
    cursor = FakeCursor(clean_staging())
    result = tasks.task_validate_staging(conn_with(cursor), fake_logger, "run-1", START, END)
    assert result["success"] is True
    assert result["rows_read"] == 10 and result["rows_quarantined"] == 0
    assert cursor.executemany_calls == []


def test_task_validate_staging_quarantines_bad_rows_and_records_field_errors(fake_logger):
    staging = clean_staging()
    good = staging["staging_raw_OrderDetails"][0]
    staging["staging_raw_OrderDetails"] = [good] + [
        {**good, "staging_raw_id_sk": i, "ProductID": 100 + i} for i in range(2, 20)          # 18 more good rows
    ] + [{**good, "staging_raw_id_sk": 99, "ProductID": 999, "Quantity": 0}]                # 1 bad row
    cursor = FakeCursor(staging)

    result = tasks.task_validate_staging(conn_with(cursor), fake_logger, "run-1", START, END)

    assert result["success"] is True                                   # 1 of 20 = 5% < 10%: quarantine, continue
    assert result["stats"]["staging_raw_OrderDetails"] == {"rows_read": 20, "rows_quarantined": 1}
    sql, rows = cursor.executemany_calls[0]
    assert "audit.validation_errors" in sql
    assert rows == [("run-1", "staging_raw_OrderDetails", 99, "Quantity", "Input should be greater than 0")]


def test_task_validate_staging_halts_when_too_many_rows_are_invalid(fake_logger):
    staging = clean_staging()
    staging["staging_raw_Shippers"] = [{"staging_raw_id_sk": 1, "ShipperID": -1, "CompanyName": ""}]
    conn = conn_with(FakeCursor(staging))
    result = tasks.task_validate_staging(conn, fake_logger, "run-1", START, END)
    assert result["success"] is False
    conn.commit.assert_called_once()                    # errors are still saved when halting


def test_task_validate_staging_reads_windowed_tables_by_loaded_date(fake_logger):
    cursor = FakeCursor(clean_staging())
    tasks.task_validate_staging(conn_with(cursor), fake_logger, "run-1", START, END)
    for sql, params in cursor.executed:
        if any(t in sql for t in config.WINDOWED_STAGING_TABLES):
            assert "WHERE loaded_date BETWEEN ? AND ?" in sql and params == (START, END)
        else:
            assert "WHERE" not in sql and params == ()


def test_task_validate_staging_empty_window_does_not_halt(fake_logger):
    staging = clean_staging()
    staging["staging_raw_Orders"], staging["staging_raw_OrderDetails"] = [], []
    result = tasks.task_validate_staging(conn_with(FakeCursor(staging)), fake_logger, "run-1", START, END)
    assert result["success"] is True
    assert result["stats"]["staging_raw_Orders"]["rows_read"] == 0


def test_task_validate_staging_halts_on_empty_table(fake_logger):
    staging = clean_staging()
    staging["staging_raw_Region"] = []
    result = tasks.task_validate_staging(conn_with(FakeCursor(staging)), fake_logger, "run-1", START, END)
    assert result["success"] is False
    assert result["stats"]["staging_raw_Region"]["rows_read"] == 0


def test_task_validate_staging_database_error_rolls_back(fake_logger):
    cursor = MagicMock()
    cursor.execute.side_effect = pyodbc.Error("08S01", "Communication link failure")
    conn = conn_with(cursor)
    assert tasks.task_validate_staging(conn, fake_logger, "run-1", START, END)["success"] is False
    conn.rollback.assert_called_once()


# ---------- audit helpers ----------
def test_start_task_log_inserts_running_row_and_commits(mock_conn):
    mock_conn.cursor.return_value.fetchone.return_value = (42,)
    task_log_id = tasks.start_task_log(mock_conn, "run-1", "update_dim_x", "staging_raw_X", "DimX")
    assert task_log_id == 42
    sql, *params = mock_conn.cursor.return_value.execute.call_args.args
    assert "INSERT INTO audit.task_logs" in sql and "'RUNNING'" in sql
    assert params == ["run-1", "update_dim_x", "staging_raw_X", "DimX"]
    mock_conn.commit.assert_called_once()


def test_finish_task_log_writes_status_counts_in_column_order_and_none_for_missing(mock_conn):
    tasks.finish_task_log(mock_conn, 42, "SUCCESS", {"rows_read": 8, "rows_inserted": 3, "success": True})
    _, *params = mock_conn.cursor.return_value.execute.call_args.args
    assert params == ["SUCCESS", 8, 3, None, None, None, 42]
    mock_conn.commit.assert_called_once()


def test_run_with_audit_marks_failed_task_as_failed(mock_conn):
    task = MagicMock(return_value={"success": False})
    with patch.object(tasks, "start_task_log", return_value=7), patch.object(tasks, "finish_task_log") as finish:
        result = tasks.run_with_audit(mock_conn, "run-1", "t", "s", "d", task, "arg1", "arg2")
    task.assert_called_once_with("arg1", "arg2")
    assert result == {"success": False}
    assert finish.call_args.args[:3] == (mock_conn, 7, "FAILED")


def test_log_skipped_task_records_skipped_status(mock_conn):
    tasks.log_skipped_task(mock_conn, "run-1", "update_fact")
    assert "'SKIPPED'" in mock_conn.cursor.return_value.execute.call_args.args[0]


# ---------- task_run_sql_script ----------
def test_task_run_sql_script_returns_counts_and_does_not_commit(mock_conn, fake_logger):
    counts = {"rows_read": 8, "rows_inserted": 8, "rows_updated": 0, "rows_deleted": 0}
    with patch.object(tasks, "execute_sql_script", return_value=counts) as run:
        result = tasks.task_run_sql_script(mock_conn, fake_logger, "update_dim_categories", {"a": "b"}, ("run-1",))
    assert result == {"success": True, **counts}
    path = run.call_args.args[1]
    assert path == config.QUERIES_DIR / "update_dim_categories.sql"
    mock_conn.commit.assert_not_called()          # run_with_audit commits work + audit together


@pytest.mark.parametrize("error", [pyodbc.Error("42000", "Incorrect syntax"), FileNotFoundError("missing.sql")])
def test_task_run_sql_script_error_rolls_back_and_reports_failure(mock_conn, fake_logger, error):
    with patch.object(tasks, "execute_sql_script", side_effect=error):
        result = tasks.task_run_sql_script(mock_conn, fake_logger, "update_fact", {}, ("run-1", None, None))
    assert result == {"success": False}
    mock_conn.rollback.assert_called_once()
    fake_logger.error.assert_called_once()


def test_every_configured_task_has_a_sql_script():
    for task in config.DIMENSION_TASKS + config.FACT_TASKS:
        assert (config.QUERIES_DIR / f"{task['task_name']}.sql").is_file(), task["task_name"]
