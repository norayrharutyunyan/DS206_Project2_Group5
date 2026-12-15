"""Unit tests for utils.py: file system and pyodbc are mocked or replaced by temporary files."""
import uuid
from unittest.mock import MagicMock, patch

import pyodbc
import pytest

import utils

VALID_CFG = """[ORDER_DDS]
driver = ODBC Driver 18 for SQL Server
server = 127.0.0.1,1433
database = ORDER_DDS
username = sa
trust_server_certificate = yes
"""


# ---------- generate_uuid ----------
def test_generate_uuid_returns_valid_unique_uuid_strings():
    first, second = utils.generate_uuid(), utils.generate_uuid()
    assert isinstance(first, str)
    assert str(uuid.UUID(first)) == first          # parses as a real UUID
    assert first != second


# ---------- read_sql_file ----------
def test_read_sql_file_returns_file_content(tmp_path):
    sql_file = tmp_path / "query.sql"
    sql_file.write_text("SELECT 1;", encoding="utf-8")
    assert utils.read_sql_file(sql_file) == "SELECT 1;"


def test_read_sql_file_missing_file_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError, match="missing.sql"):
        utils.read_sql_file(tmp_path / "missing.sql")


def test_read_sql_file_uses_mocked_file_system():
    with patch("utils.Path.is_file", return_value=True), \
         patch("utils.Path.read_text", return_value="SELECT 42;") as read_text:
        assert utils.read_sql_file("any/where.sql") == "SELECT 42;"
    read_text.assert_called_once_with(encoding="utf-8")


# ---------- load_db_config ----------
def test_load_db_config_returns_section_as_dict(tmp_path):
    cfg = tmp_path / "db.cfg"
    cfg.write_text(VALID_CFG, encoding="utf-8")
    config = utils.load_db_config(cfg)
    assert config["database"] == "ORDER_DDS"
    assert config["server"] == "127.0.0.1,1433"
    assert "password" not in config


def test_load_db_config_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        utils.load_db_config(tmp_path / "nope.cfg")


def test_load_db_config_missing_section_raises(tmp_path):
    cfg = tmp_path / "db.cfg"
    cfg.write_text(VALID_CFG, encoding="utf-8")
    with pytest.raises(KeyError):
        utils.load_db_config(cfg, section="WRONG")


@pytest.mark.parametrize("content", [
    "[ORDER_DDS]\n",                                            # empty section
    "[ORDER_DDS]\ndriver = x\nserver = y\ndatabase =\nusername = sa\n",   # empty value
    "[ORDER_DDS]\ndriver = x\nserver = y\n",                    # keys missing
])
def test_load_db_config_empty_or_incomplete_section_raises(tmp_path, content):
    cfg = tmp_path / "db.cfg"
    cfg.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="missing"):
        utils.load_db_config(cfg)


# ---------- get_db_password ----------
def test_get_db_password_reads_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(utils.PASSWORD_ENV_VAR, "Secret_123")
    assert utils.get_db_password(tmp_path / "no.env") == "Secret_123"


@pytest.mark.parametrize("value", [None, ""])
def test_get_db_password_missing_or_empty_raises(monkeypatch, tmp_path, value):
    if value is None:
        monkeypatch.delenv(utils.PASSWORD_ENV_VAR, raising=False)
    else:
        monkeypatch.setenv(utils.PASSWORD_ENV_VAR, value)
    with patch("utils.load_dotenv"):               # make sure no real .env file is loaded
        with pytest.raises(EnvironmentError, match=utils.PASSWORD_ENV_VAR):
            utils.get_db_password(tmp_path / "no.env")


# ---------- build_connection_string / get_connection ----------
def test_build_connection_string_contains_all_parts():
    config = {"driver": "ODBC Driver 18 for SQL Server", "server": "127.0.0.1,1433",
              "database": "ORDER_DDS", "username": "sa", "trust_server_certificate": "yes"}
    conn_str = utils.build_connection_string(config, "pw;1")
    assert "DRIVER={ODBC Driver 18 for SQL Server};" in conn_str
    assert "SERVER=127.0.0.1,1433;" in conn_str
    assert "DATABASE=ORDER_DDS;" in conn_str
    assert "PWD={pw;1};" in conn_str
    assert "TrustServerCertificate=yes;" in conn_str


def test_build_connection_string_trust_defaults_to_no():
    config = {"driver": "d", "server": "s", "database": "db", "username": "u"}
    assert "TrustServerCertificate=no;" in utils.build_connection_string(config, "pw")


def test_get_connection_opens_pyodbc_with_autocommit_off(tmp_path, monkeypatch):
    cfg = tmp_path / "db.cfg"
    cfg.write_text(VALID_CFG, encoding="utf-8")
    monkeypatch.setenv(utils.PASSWORD_ENV_VAR, "Secret_123")
    with patch("utils.pyodbc.connect") as connect:
        utils.get_connection(cfg, env_path=tmp_path / "no.env")
    conn_str = connect.call_args.args[0]
    assert "PWD={Secret_123};" in conn_str
    assert connect.call_args.kwargs["autocommit"] is False


def test_get_connection_propagates_pyodbc_error(tmp_path, monkeypatch):
    cfg = tmp_path / "db.cfg"
    cfg.write_text(VALID_CFG, encoding="utf-8")
    monkeypatch.setenv(utils.PASSWORD_ENV_VAR, "Secret_123")
    with patch("utils.pyodbc.connect", side_effect=pyodbc.Error("HYT00", "Login timeout expired")):
        with pytest.raises(pyodbc.Error):
            utils.get_connection(cfg, env_path=tmp_path / "no.env")


# ---------- execute_sql_script ----------
def test_execute_sql_script_fills_placeholders_passes_params_and_returns_last_row(tmp_path):
    script = tmp_path / "s.sql"
    script.write_text("SELECT * FROM [{database_name}].[{table_name}] WHERE x = ?;", encoding="utf-8")
    cursor = MagicMock()
    cursor.description = [("rows_read",), ("rows_inserted",)]
    cursor.fetchone.return_value = (8, 8)
    cursor.nextset.return_value = False

    result = utils.execute_sql_script(cursor, script, {"database_name": "ORDER_DDS", "table_name": "DimX"}, ("run-1",))

    cursor.execute.assert_called_once_with("SELECT * FROM [ORDER_DDS].[DimX] WHERE x = ?;", "run-1")
    assert result == {"rows_read": 8, "rows_inserted": 8}


def test_execute_sql_script_returns_none_when_script_selects_nothing(tmp_path):
    script = tmp_path / "s.sql"
    script.write_text("UPDATE t SET a = 1;", encoding="utf-8")
    cursor = MagicMock()
    cursor.description = None
    cursor.nextset.return_value = False
    assert utils.execute_sql_script(cursor, script, {}) is None


def test_execute_sql_script_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        utils.execute_sql_script(MagicMock(), tmp_path / "missing.sql", {})


def test_execute_sql_script_surfaces_errors_from_later_statements(tmp_path):
    script = tmp_path / "s.sql"
    script.write_text("SELECT 1; SELECT 1/0;", encoding="utf-8")
    cursor = MagicMock()
    cursor.description = None
    cursor.nextset.side_effect = pyodbc.Error("22012", "Divide by zero error encountered")
    with pytest.raises(pyodbc.Error):
        utils.execute_sql_script(cursor, script, {})
