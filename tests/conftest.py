"""Shared pytest fixtures: fake database objects for unit tests, sample staging rows."""
from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest


class FakeCursor:
    """A minimal stand-in for a pyodbc cursor.

    `results` maps a piece of SQL text (e.g. a staging table name) to the rows a SELECT on it returns,
    as a list of dicts. Every executed statement is recorded in `executed`.
    """

    def __init__(self, results=None):
        self.results = results or {}
        self.executed = []            # (sql, params) of every execute()
        self.executemany_calls = []   # (sql, rows) of every executemany()
        self.description = None
        self._rows = []

    def execute(self, sql, *params):
        self.executed.append((sql, params))
        self.description, self._rows = None, []
        for marker, rows in self.results.items():
            if f"[{marker}]" in sql or marker in sql.split():
                columns = list(rows[0].keys()) if rows else ["staging_raw_id_sk"]
                self.description = [(col,) for col in columns]
                self._rows = [tuple(row[col] for col in columns) for row in rows]
                break
        return self

    def executemany(self, sql, rows):
        self.executemany_calls.append((sql, list(rows)))

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


@pytest.fixture
def fake_logger():
    """A logger replacement that records calls instead of writing files."""
    return MagicMock()


@pytest.fixture
def mock_conn():
    """A connection replacement whose cursor() always returns the same MagicMock cursor."""
    conn = MagicMock()
    conn.cursor.return_value = MagicMock()
    return conn


@pytest.fixture
def valid_order_detail():
    return {"staging_raw_id_sk": 1, "OrderID": 10248, "ProductID": 11,
            "UnitPrice": Decimal("14.0000"), "Quantity": 12, "Discount": 0.0}


@pytest.fixture
def valid_order():
    return {"staging_raw_id_sk": 1, "OrderID": 10248, "CustomerID": "VINET", "EmployeeID": 5,
            "OrderDate": datetime(1996, 7, 4), "RequiredDate": datetime(1996, 8, 1),
            "ShippedDate": datetime(1996, 7, 16), "ShipVia": 3, "Freight": Decimal("32.38"),
            "TerritoryID": "01581"}


@pytest.fixture
def valid_employee():
    return {"staging_raw_id_sk": 1, "EmployeeID": 1, "LastName": "Davolio", "FirstName": "Nancy",
            "BirthDate": datetime(1948, 12, 8), "HireDate": datetime(1992, 5, 1), "ReportsTo": 2}
