"""Orchestration tests for DimensionalDataFlow (and the CLI): every task is mocked, no database needed."""
import uuid
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

import main
from pipeline_dimensional_data import config, flow

START, END = date(1996, 7, 1), date(1998, 5, 31)
SQL_TASK_NAMES = [t["task_name"] for t in config.DIMENSION_TASKS + config.FACT_TASKS]


@pytest.fixture
def mocked(fake_logger):
    """Patch everything DimensionalDataFlow talks to; yield the mocks so tests can steer and inspect them."""
    conn = MagicMock()
    with patch.object(flow, "get_connection", return_value=conn), \
         patch.object(flow, "get_logger", return_value=fake_logger), \
         patch.object(flow, "load_db_config", return_value={"database": "ORDER_DDS"}), \
         patch.object(flow.tasks, "task_load_staging", return_value={"success": True}) as load, \
         patch.object(flow.tasks, "task_validate_staging", return_value={"success": True}) as validate, \
         patch.object(flow.tasks, "task_run_sql_script", return_value={"success": True}) as run_sql, \
         patch.object(flow.tasks, "log_skipped_task") as skipped, \
         patch.object(flow.tasks, "run_with_audit",
                      side_effect=lambda c, eid, name, src, tgt, func, *args: func(*args)) as audited:
        yield {"conn": conn, "load": load, "validate": validate, "run_sql": run_sql,
               "skipped": skipped, "audited": audited}


def sql_tasks_called(run_sql_mock) -> list:
    return [c.args[2] for c in run_sql_mock.call_args_list]


def run_status(conn) -> str:
    """The status written by the last UPDATE of audit.pipeline_runs."""
    updates = [c.args for c in conn.cursor.return_value.execute.call_args_list
               if "UPDATE audit.pipeline_runs" in c.args[0]]
    return updates[-1][1]


# ---------- __init__ ----------
def test_init_creates_a_unique_uuid_execution_id(mocked):
    first, second = flow.DimensionalDataFlow(), flow.DimensionalDataFlow()
    assert str(uuid.UUID(first.execution_id)) == first.execution_id
    assert first.execution_id != second.execution_id


# ---------- happy path ----------
def test_all_tasks_run_in_order_when_everything_succeeds(mocked):
    result = flow.DimensionalDataFlow().exec(START, END)

    assert result == {"success": True}
    mocked["load"].assert_called_once()
    mocked["validate"].assert_called_once()
    assert sql_tasks_called(mocked["run_sql"]) == SQL_TASK_NAMES          # every SQL task, in config order
    mocked["skipped"].assert_not_called()
    assert run_status(mocked["conn"]) == "SUCCESS"
    mocked["conn"].close.assert_called_once()


def test_every_task_goes_through_the_audit_wrapper(mocked):
    flow.DimensionalDataFlow().exec(START, END)
    audited_names = [c.args[2] for c in mocked["audited"].call_args_list]
    assert audited_names == ["load_staging", "validate_staging"] + SQL_TASK_NAMES


def test_fact_tasks_receive_the_date_window_and_dimension_tasks_do_not(mocked):
    f = flow.DimensionalDataFlow()
    f.exec(START, END)
    params = {c.args[2]: c.args[4] for c in mocked["run_sql"].call_args_list}
    assert params["update_fact"] == (f.execution_id, START, END)
    assert params["update_fact_error"] == (f.execution_id, START, END)
    assert params["update_dim_customers"] == (f.execution_id,)


def test_staging_and_validation_receive_the_date_window(mocked):
    f = flow.DimensionalDataFlow()
    f.exec(START, END)
    assert mocked["load"].call_args.args[2:] == (START, END)
    assert mocked["validate"].call_args.args[2:] == (f.execution_id, START, END)


def test_dimension_tasks_get_their_placeholders(mocked):
    flow.DimensionalDataFlow().exec(START, END)
    identifiers = {c.args[2]: c.args[3] for c in mocked["run_sql"].call_args_list}
    assert identifiers["update_dim_region"]["history_table"] == "DimRegion_History"
    assert identifiers["update_dim_customers"]["dk_sequence"] == "seq_DimCustomers_DK"
    assert identifiers["update_fact"]["database_name"] == "ORDER_DDS"


# ---------- gating: downstream tasks are skipped after a failure ----------
def test_failed_staging_load_skips_every_downstream_task(mocked):
    mocked["load"].return_value = {"success": False}
    result = flow.DimensionalDataFlow().exec(START, END)

    assert result == {"success": False}
    mocked["validate"].assert_not_called()
    mocked["run_sql"].assert_not_called()
    assert mocked["skipped"].call_count == 1 + len(SQL_TASK_NAMES)       # validation + all SQL tasks
    assert run_status(mocked["conn"]) == "FAILED"


def test_failed_validation_skips_all_sql_tasks(mocked):
    mocked["validate"].return_value = {"success": False}
    assert flow.DimensionalDataFlow().exec(START, END) == {"success": False}
    mocked["run_sql"].assert_not_called()
    skipped_names = [c.args[2] for c in mocked["skipped"].call_args_list]
    assert skipped_names == SQL_TASK_NAMES


def test_failed_dimension_task_stops_the_rest(mocked):
    mocked["run_sql"].side_effect = lambda conn, log, name, ids, params: {"success": name != "update_dim_products"}
    result = flow.DimensionalDataFlow().exec(START, END)

    assert result == {"success": False}
    called = sql_tasks_called(mocked["run_sql"])
    assert called[-1] == "update_dim_products"                            # nothing ran after the failure
    assert "update_fact" not in called
    skipped_names = [c.args[2] for c in mocked["skipped"].call_args_list]
    assert skipped_names == SQL_TASK_NAMES[SQL_TASK_NAMES.index("update_dim_products") + 1:]


def test_failed_fact_task_skips_fact_error(mocked):
    mocked["run_sql"].side_effect = lambda conn, log, name, ids, params: {"success": name != "update_fact"}
    assert flow.DimensionalDataFlow().exec(START, END) == {"success": False}
    assert [c.args[2] for c in mocked["skipped"].call_args_list] == ["update_fact_error"]


# ---------- unexpected errors ----------
def test_connection_failure_returns_failure_without_running_tasks(mocked):
    with patch.object(flow, "get_connection", side_effect=Exception("Login timeout expired")):
        assert flow.DimensionalDataFlow().exec(START, END) == {"success": False}
    mocked["load"].assert_not_called()


def test_unexpected_exception_marks_run_failed_and_closes_connection(mocked):
    mocked["audited"].side_effect = RuntimeError("boom")
    assert flow.DimensionalDataFlow().exec(START, END) == {"success": False}
    mocked["conn"].rollback.assert_called()
    assert run_status(mocked["conn"]) == "FAILED"
    mocked["conn"].close.assert_called_once()


# ---------- CLI (main.py) ----------
def test_cli_parses_dates():
    args = main.parse_args(["--start_date=1996-07-01", "--end_date=1998-05-31"])
    assert (args.start_date, args.end_date) == (START, END)


@pytest.mark.parametrize("argv", [
    ["--start_date=1998-01-01", "--end_date=1997-01-01"],     # start after end
    ["--start_date=tomorrow", "--end_date=1997-01-01"],       # not a date
    ["--start_date=1996-07-01"],                              # end_date missing
])
def test_cli_rejects_bad_arguments(argv):
    with pytest.raises(SystemExit):
        main.parse_args(argv)


@pytest.mark.parametrize("success, exit_code", [(True, 0), (False, 1)])
def test_cli_exit_code_reflects_flow_result(success, exit_code):
    with patch.object(main, "DimensionalDataFlow") as flow_class:
        flow_class.return_value.exec.return_value = {"success": success}
        flow_class.return_value.execution_id = "run-1"
        assert main.main(["--start_date=1996-07-01", "--end_date=1998-05-31"]) == exit_code
