"""Pipeline tasks."""
from datetime import date

import pandas as pd

from utils import execute_sql_script
from pipeline_dimensional_data import config, validators


def read_source_workbook(source_path=config.SOURCE_FILE) -> dict:
    """Read every sheet of the source Excel file as raw values, empty cells -> None."""
    sheets = pd.read_excel(source_path, sheet_name=None, dtype=object)
    return {name: df.where(pd.notna(df), None) for name, df in sheets.items()}


def select_window(sheets: dict, start_date, end_date) -> dict:
    """Decide what to load and stamp every row with its loaded_date.

    - Orders: only orders whose OrderDate is in [start_date, end_date]; loaded_date = the order date.
    - OrderDetails: only lines of those orders; loaded_date = their order's date. Lines whose order does not
      exist at all have no date, so they get loaded_date = end_date (they are reported in fact_error).
    - Every other sheet (reference data): all rows; loaded_date = today.
    """
    start, end = pd.Timestamp(start_date), pd.Timestamp(end_date)
    orders = sheets["Orders"]
    order_days = pd.to_datetime(orders["OrderDate"], errors="coerce").dt.normalize()
    day_by_order = dict(zip(orders["OrderID"], order_days))

    selected = {}
    for sheet_name, df in sheets.items():
        if sheet_name == "Orders":
            keep = order_days.between(start, end)
            out = df[keep].copy()
            out["loaded_date"] = [day.date() for day in order_days[keep]]
        elif sheet_name == "OrderDetails":
            days = pd.to_datetime(df["OrderID"].map(day_by_order))
            keep = days.between(start, end) | ~df["OrderID"].isin(day_by_order.keys())
            out = df[keep].copy()
            out["loaded_date"] = [end_date if pd.isna(day) else day.date() for day in days[keep]]
        else:
            out = df.copy()
            out["loaded_date"] = date.today()
        selected[sheet_name] = out
    return selected


def reload_staging_table(cursor, df: pd.DataFrame, table_name: str, schema: str = "dbo", window=None) -> tuple:
    """Refresh one staging table and insert all rows of df. Does NOT commit.

    window=(start_date, end_date): delete only the rows whose loaded_date is in the window.
    window=None: empty the whole table (TRUNCATE).
    Returns (rows_inserted, rows_deleted); rows_deleted is None after a TRUNCATE.
    """
    if window is None:
        cursor.execute(f"TRUNCATE TABLE [{schema}].[{table_name}];")
        deleted = None
    else:
        cursor.execute(f"DELETE FROM [{schema}].[{table_name}] WHERE loaded_date BETWEEN ? AND ?;", *window)
        deleted = cursor.rowcount

    columns = list(df.columns)
    column_list = ", ".join(f"[{col}]" for col in columns)
    placeholders = ", ".join("?" for _ in columns)
    rows = list(df.itertuples(index=False, name=None))
    if rows:
        cursor.executemany(
            f"INSERT INTO [{schema}].[{table_name}] ({column_list}) VALUES ({placeholders});",
            rows,
        )
    return len(rows), deleted


def task_load_staging(conn, logger, start_date, end_date, source_path=config.SOURCE_FILE) -> dict:
    """Refresh staging in ONE transaction: windowed tables by loaded_date, reference tables completely."""
    try:
        sheets = select_window(read_source_workbook(source_path), start_date, end_date)
        cursor = conn.cursor()
        inserted_total, deleted_total = 0, 0
        for sheet_name, table_name in config.STAGING_TABLES.items():
            windowed = table_name in config.WINDOWED_STAGING_TABLES
            inserted, deleted = reload_staging_table(
                cursor, sheets[sheet_name], table_name, config.STAGING_SCHEMA,
                window=(start_date, end_date) if windowed else None,
            )
            inserted_total += inserted
            deleted_total += deleted or 0
            how = f"window {start_date}..{end_date}, {deleted} old rows deleted" if windowed else "full refresh"
            logger.info(f"{sheet_name} -> {table_name}: {inserted} rows loaded ({how})")
        conn.commit()
        logger.info("Staging load committed")
        return {"success": True, "rows_read": inserted_total, "rows_inserted": inserted_total,
                "rows_deleted": deleted_total}
    except Exception as exc:
        conn.rollback()
        logger.error(f"Staging load failed, rolled back: {exc}")
        return {"success": False}


def task_validate_staging(conn, logger, execution_id: str, start_date, end_date) -> dict:
    """Validate this run's staging rows; record failures in audit.validation_errors.

    Windowed tables: only rows whose loaded_date is in the window. Reference tables: all rows.
    Returns success False (halt) if a reference table is empty or any table's invalid share exceeds
    config.MAX_INVALID_SHARE. An empty window is allowed (a period without orders is legitimate).
    Errors are committed even when halting.
    """
    stats, halt_reasons = {}, []
    try:
        cursor = conn.cursor()
        for table in config.STAGING_TABLES.values():
            model, key_columns = validators.STAGING_MODELS[table]
            windowed = table in config.WINDOWED_STAGING_TABLES
            if windowed:
                cursor.execute(f"SELECT * FROM [{config.STAGING_SCHEMA}].[{table}] "
                               f"WHERE loaded_date BETWEEN ? AND ?;", start_date, end_date)
            else:
                cursor.execute(f"SELECT * FROM [{config.STAGING_SCHEMA}].[{table}];")
            columns = [col[0] for col in cursor.description]
            rows = [dict(zip(columns, values)) for values in cursor.fetchall()]

            if not rows:
                stats[table] = {"rows_read": 0, "rows_quarantined": 0}
                if windowed:
                    logger.info(f"{table}: no rows in the window {start_date}..{end_date}")
                else:
                    halt_reasons.append(f"{table} is empty")
                continue

            errors = validators.validate_rows(rows, model) + validators.find_duplicate_keys(rows, key_columns)
            bad_ids = {e["staging_raw_id"] for e in errors}
            if errors:
                cursor.executemany(
                    "INSERT INTO audit.validation_errors "
                    "(execution_id, staging_table, staging_raw_id, field_name, error_message) "
                    "VALUES (?, ?, ?, ?, ?);",
                    [(execution_id, table, e["staging_raw_id"], e["field_name"], e["error_message"][:1000])
                     for e in errors],
                )

            stats[table] = {"rows_read": len(rows), "rows_quarantined": len(bad_ids)}
            logger.info(f"{table}: {len(rows)} rows read, {len(bad_ids)} quarantined, {len(errors)} errors")
            if len(bad_ids) / len(rows) > config.MAX_INVALID_SHARE:
                halt_reasons.append(f"{table}: {len(bad_ids)}/{len(rows)} rows invalid")

        conn.commit()
        totals = {"rows_read": sum(s["rows_read"] for s in stats.values()),
                  "rows_quarantined": sum(s["rows_quarantined"] for s in stats.values())}
        if halt_reasons:
            logger.error("Validation halted the run: " + "; ".join(halt_reasons))
            return {"success": False, "stats": stats, **totals}
        return {"success": True, "stats": stats, **totals}
    except Exception as exc:
        conn.rollback()
        logger.error(f"Validation failed, rolled back: {exc}")
        return {"success": False, "stats": stats}


AUDIT_COUNT_COLUMNS = ("rows_read", "rows_inserted", "rows_updated", "rows_deleted", "rows_quarantined")


def start_task_log(conn, execution_id: str, task_name: str, source_table=None, target_table=None) -> int:
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO audit.task_logs (execution_id, task_name, source_table, target_table, status) "
        "OUTPUT inserted.task_log_id VALUES (?, ?, ?, ?, 'RUNNING');",
        execution_id, task_name, source_table, target_table,
    )
    task_log_id = cursor.fetchone()[0]
    conn.commit()
    return task_log_id


def finish_task_log(conn, task_log_id: int, status: str, counts: dict = None) -> None:
    counts = counts or {}
    conn.cursor().execute(
        "UPDATE audit.task_logs SET ended_at = SYSDATETIME(), status = ?, rows_read = ?, rows_inserted = ?, "
        "rows_updated = ?, rows_deleted = ?, rows_quarantined = ? WHERE task_log_id = ?;",
        status, *(counts.get(col) for col in AUDIT_COUNT_COLUMNS), task_log_id,
    )
    conn.commit()


def log_skipped_task(conn, execution_id: str, task_name: str, source_table=None, target_table=None) -> None:
    conn.cursor().execute(
        "INSERT INTO audit.task_logs (execution_id, task_name, source_table, target_table, ended_at, status) "
        "VALUES (?, ?, ?, ?, SYSDATETIME(), 'SKIPPED');",
        execution_id, task_name, source_table, target_table,
    )
    conn.commit()


def run_with_audit(conn, execution_id: str, task_name: str, source_table, target_table, task_func, *args) -> dict:
    task_log_id = start_task_log(conn, execution_id, task_name, source_table, target_table)
    result = task_func(*args)
    finish_task_log(conn, task_log_id, "SUCCESS" if result.get("success") else "FAILED", result)
    return result


def task_run_sql_script(conn, logger, task_name: str, identifiers: dict, params: tuple) -> dict:
    try:
        counts = execute_sql_script(conn.cursor(), config.QUERIES_DIR / f"{task_name}.sql", identifiers, params) or {}
        logger.info(f"{task_name}: {counts}")
        return {"success": True, **counts}
    except Exception as exc:
        conn.rollback()
        logger.error(f"{task_name} failed, rolled back: {exc}")
        return {"success": False}
