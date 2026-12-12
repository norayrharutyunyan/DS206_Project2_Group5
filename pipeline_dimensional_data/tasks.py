"""Pipeline tasks. Each task_* function returns {'success': True} or {'success': False}."""
import pandas as pd

from pipeline_dimensional_data import config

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