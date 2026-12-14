"""Flow-agnostic helpers: UUIDs, reading SQL files, DB config, DB connections.

Nothing here knows about orders, dimensions or SCDs. Functions raise clear
exceptions on bad input instead of returning None, and never log themselves.
"""
import configparser
import os
import uuid
from pathlib import Path

import pyodbc
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "sql_server_config.cfg"
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"
PASSWORD_ENV_VAR = "MSSQL_SA_PASSWORD"
REQUIRED_CONFIG_KEYS = ("driver", "server", "database", "username")

def generate_uuid() -> str:
    """Return a new random UUID as a string (used as execution_id)."""
    return str(uuid.uuid4())


def read_sql_file(path) -> str:
    """Return the text of a .sql file; raise FileNotFoundError if it is missing."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"SQL file not found: {path}")
    return path.read_text(encoding="utf-8")

def load_db_config(config_path=DEFAULT_CONFIG_PATH, section: str = "ORDER_DDS") -> dict:
    """Return one section of the .cfg file as a dict; raise if file/section/keys are missing."""
    config_path = Path(config_path)
    parser = configparser.ConfigParser()
    if not parser.read(config_path, encoding="utf-8"):
        raise FileNotFoundError(f"Config file not found: {config_path}")
    if not parser.has_section(section):
        raise KeyError(f"Section [{section}] not found in {config_path}")

    config = dict(parser[section])
    missing = [key for key in REQUIRED_CONFIG_KEYS if not config.get(key)]
    if missing:
        raise ValueError(f"Section [{section}] in {config_path} is missing: {', '.join(missing)}")
    return config

def get_db_password(env_path=DEFAULT_ENV_PATH) -> str:
    """Return the SQL Server password from the environment (.env at the project root)."""
    load_dotenv(env_path)
    password = os.environ.get(PASSWORD_ENV_VAR)
    if not password:
        raise EnvironmentError(
            f"{PASSWORD_ENV_VAR} is not set. Copy .env.example to .env in the project root "
            "and set your password."
        )
    return password

def build_connection_string(config: dict, password: str) -> str:
    """Build an ODBC connection string from a config dict and a password."""
    trust = "yes" if config.get("trust_server_certificate", "no").lower() == "yes" else "no"
    return (
        f"DRIVER={{{config['driver']}}};"
        f"SERVER={config['server']};"
        f"DATABASE={config['database']};"
        f"UID={config['username']};"
        f"PWD={{{password}}};"
        f"TrustServerCertificate={trust};"
    )


def get_connection(config_path=DEFAULT_CONFIG_PATH, section: str = "ORDER_DDS",
                   env_path=DEFAULT_ENV_PATH) -> pyodbc.Connection:
    """Open a connection to ORDER_DDS with autocommit OFF (caller commits or rolls back)."""
    config = load_db_config(config_path, section)
    password = get_db_password(env_path)
    return pyodbc.connect(build_connection_string(config, password), autocommit=False, timeout=10)


def execute_sql_script(cursor, path, identifiers: dict, params: tuple = ()) -> dict | None:
    """Run a parametrized .sql file and return its last result row as a dict.

    identifiers fill the {placeholders} (names); params fill the ? marks (values).
    Does NOT commit: the caller owns the transaction.
    """
    sql = read_sql_file(path).format(**identifiers)
    cursor.execute(sql, *params)
    result = None
    while True:
        if cursor.description is not None:
            columns = [col[0] for col in cursor.description]
            row = cursor.fetchone()
            if row is not None:
                result = dict(zip(columns, row))
        if not cursor.nextset():
            break
    return result