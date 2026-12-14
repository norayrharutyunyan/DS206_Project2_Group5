"""DimensionalDataFlow: runs staging, validation and all ETL tasks in order, with audit logging."""
from logger import get_logger
from utils import generate_uuid, get_connection, load_db_config
from pipeline_dimensional_data import config, tasks


class DimensionalDataFlow:
    """One pipeline run. Every task runs only if all tasks before it succeeded."""

    def __init__(self):
        self.execution_id = generate_uuid()
        self.logger = get_logger(self.execution_id)

    def _register_run(self, conn, start_date, end_date) -> None:
        conn.cursor().execute(
            "INSERT INTO audit.pipeline_runs (execution_id, start_date_param, end_date_param, status) "
            "VALUES (?, ?, ?, 'RUNNING');",
            self.execution_id, start_date, end_date,
        )
        conn.commit()

    def _finish_run(self, conn, status: str, error_message: str = None) -> None:
        conn.cursor().execute(
            "UPDATE audit.pipeline_runs SET ended_at = SYSDATETIME(), status = ?, error_message = ? "
            "WHERE execution_id = ?;",
            status, error_message, self.execution_id,
        )
        conn.commit()

    def _build_steps(self, conn, start_date, end_date) -> list:
        """Every step as (task_name, source_table, target_table, task_function, arguments), in run order."""
        base = {"database_name": load_db_config()["database"], "schema_name": config.DIMENSIONAL_SCHEMA}
        steps = [
            ("load_staging", config.SOURCE_FILE.name, "staging_raw_*",
             tasks.task_load_staging, (conn, self.logger)),
            ("validate_staging", "staging_raw_*", "audit.validation_errors",
             tasks.task_validate_staging, (conn, self.logger, self.execution_id)),
        ]
        for task in config.DIMENSION_TASKS:
            steps.append((task["task_name"], task["staging_table"], task["table_name"], tasks.task_run_sql_script,
                          (conn, self.logger, task["task_name"], {**base, **task}, (self.execution_id,))))
        for task in config.FACT_TASKS:
            steps.append((task["task_name"], task["staging_table"], task["table_name"], tasks.task_run_sql_script,
                          (conn, self.logger, task["task_name"], {**base, **task},
                           (self.execution_id, start_date, end_date))))
        return steps

    def exec(self, start_date, end_date) -> dict:
        """Run the whole pipeline for the given fact window; return {'success': True/False}."""
        self.logger.info(f"Run started: start_date={start_date}, end_date={end_date}")
        try:
            conn = get_connection()
        except Exception as exc:
            self.logger.error(f"Cannot connect to the database: {exc}")
            return {"success": False}

        try:
            self._register_run(conn, start_date, end_date)
            steps = self._build_steps(conn, start_date, end_date)
            for position, (name, source, target, func, args) in enumerate(steps):
                result = tasks.run_with_audit(conn, self.execution_id, name, source, target, func, *args)
                if not result.get("success"):
                    remaining = steps[position + 1:]
                    for skipped_name, skipped_source, skipped_target, _, _ in remaining:
                        tasks.log_skipped_task(conn, self.execution_id, skipped_name, skipped_source, skipped_target)
                    message = f"Task '{name}' failed; {len(remaining)} downstream task(s) skipped"
                    self.logger.error(message)
                    self._finish_run(conn, "FAILED", message)
                    return {"success": False}
            self._finish_run(conn, "SUCCESS")
            self.logger.info("Run finished successfully")
            return {"success": True}
        except Exception as exc:
            conn.rollback()
            self.logger.error(f"Run failed: {exc}")
            try:
                self._finish_run(conn, "FAILED", str(exc))
            except Exception:
                pass  # e.g. the run could not even be registered
            return {"success": False}
        finally:
            conn.close()