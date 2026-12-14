"""Pipeline tasks. Each task_* function returns {'success': True} or {'success': False}."""
import pandas as pd

from pipeline_dimensional_data import config, validators
from utils import execute_sql_script


def read_source_workbook(source_path=config.SOURCE_FILE) -> dict:
    """Read every sheet of the source Excel file as raw values, empty cells -> None."""
    sheets = pd.read_excel(source_path, sheet_name=None, dtype=object)
    return {name: df.where(pd.notna(df), None) for name, df in sheets.items()}

def reload_staging_table(cursor, df: pd.DataFrame, table_name: str, schema: str = "dbo") -> int:
    """Empty one staging table and insert all rows of df. Does NOT commit."""
    columns = list(df.columns)
    column_list = ", ".join(f"[{col}]" for col in columns)
    placeholders = ", ".join("?" for _ in columns)

    cursor.execute(f"TRUNCATE TABLE [{schema}].[{table_name}];")
    rows = list(df.itertuples(index=False, name=None))
    if rows:
        cursor.executemany(
            f"INSERT INTO [{schema}].[{table_name}] ({column_list}) VALUES ({placeholders});",
            rows,
        )
    return len(rows)

def task_load_staging(conn, logger, source_path=config.SOURCE_FILE) -> dict:
    """Reload all staging_raw tables from the source workbook in ONE transaction."""
    try:
        sheets = read_source_workbook(source_path)
        cursor = conn.cursor()
        total = 0
        for sheet_name, table_name in config.STAGING_TABLES.items():
            inserted = reload_staging_table(cursor, sheets[sheet_name], table_name)
            logger.info(f"{sheet_name} -> {table_name}: {inserted} rows loaded")
            total += inserted
        conn.commit()
        logger.info("Staging load committed")
        return {"success": True, "rows_read": total, "rows_inserted": total}
    except Exception as exc:
        conn.rollback()
        logger.error(f"Staging load failed, rolled back: {exc}")
        return {"success": False}


def task_validate_staging(conn, logger, execution_id: str) -> dict:
    """Validate every staging table; record failures in audit.validation_errors.

    Returns success False (halt) if any table is empty or its invalid share
    exceeds config.MAX_INVALID_SHARE. Errors are committed even when halting.
    """
    stats, halt_reasons = {}, []
    try:
        cursor = conn.cursor()
        for table in config.STAGING_TABLES.values():
            model, key_columns = validators.STAGING_MODELS[table]
            cursor.execute(f"SELECT * FROM [{config.STAGING_SCHEMA}].[{table}];")
            columns = [col[0] for col in cursor.description]
            rows = [dict(zip(columns, values)) for values in cursor.fetchall()]

            if not rows:
                stats[table] = {"rows_read": 0, "rows_quarantined": 0}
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
    """Insert a RUNNING row into audit.task_logs, COMMIT it (so it survives a later rollback), return its id."""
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
    """Close a task_logs row with its status and counts, and COMMIT (together with the task's own changes)."""
    counts = counts or {}
    conn.cursor().execute(
        "UPDATE audit.task_logs SET ended_at = SYSDATETIME(), status = ?, rows_read = ?, rows_inserted = ?, "
        "rows_updated = ?, rows_deleted = ?, rows_quarantined = ? WHERE task_log_id = ?;",
        status, *(counts.get(col) for col in AUDIT_COUNT_COLUMNS), task_log_id,
    )
    conn.commit()


def log_skipped_task(conn, execution_id: str, task_name: str, source_table=None, target_table=None) -> None:
    """Record a task that did not run because an upstream task failed."""
    conn.cursor().execute(
        "INSERT INTO audit.task_logs (execution_id, task_name, source_table, target_table, ended_at, status) "
        "VALUES (?, ?, ?, ?, SYSDATETIME(), 'SKIPPED');",
        execution_id, task_name, source_table, target_table,
    )
    conn.commit()


def run_with_audit(conn, execution_id: str, task_name: str, source_table, target_table, task_func, *args) -> dict:
    """Run any task between a start and a finish row in audit.task_logs; return the task's result."""
    task_log_id = start_task_log(conn, execution_id, task_name, source_table, target_table)
    result = task_func(*args)
    finish_task_log(conn, task_log_id, "SUCCESS" if result.get("success") else "FAILED", result)
    return result


def task_run_sql_script(conn, logger, task_name: str, identifiers: dict, params: tuple) -> dict:
    """Run queries/<task_name>.sql. Does NOT commit on success: run_with_audit commits work + audit together."""
    try:
        counts = execute_sql_script(conn.cursor(), config.QUERIES_DIR / f"{task_name}.sql", identifiers, params) or {}
        logger.info(f"{task_name}: {counts}")
        return {"success": True, **counts}
    except Exception as exc:
        conn.rollback()
        logger.error(f"{task_name} failed, rolled back: {exc}")
        return {"success": False}