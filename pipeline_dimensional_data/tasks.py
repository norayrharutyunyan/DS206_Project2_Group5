"""Pipeline tasks. Each task_* function returns {'success': True} or {'success': False}."""
import pandas as pd

from pipeline_dimensional_data import config, validators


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
        for sheet_name, table_name in config.STAGING_TABLES.items():
            inserted = reload_staging_table(cursor, sheets[sheet_name], table_name)
            logger.info(f"{sheet_name} -> {table_name}: {inserted} rows loaded")
        conn.commit()
        logger.info("Staging load committed")
        return {"success": True}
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
        if halt_reasons:
            logger.error("Validation halted the run: " + "; ".join(halt_reasons))
            return {"success": False, "stats": stats}
        return {"success": True, "stats": stats}
    except Exception as exc:
        conn.rollback()
        logger.error(f"Validation failed, rolled back: {exc}")
        return {"success": False, "stats": stats}