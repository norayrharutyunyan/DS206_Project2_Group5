"""Unit tests for the Pydantic staging models and the duplicate-key check."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from pipeline_dimensional_data import validators as v


# ---------- valid records are accepted ----------
@pytest.mark.parametrize("model, row", [
    (v.Categories,  {"staging_raw_id_sk": 1, "CategoryID": 1, "CategoryName": "Beverages"}),
    (v.Customers,   {"staging_raw_id_sk": 1, "CustomerID": "ALFKI", "CompanyName": "Alfreds Futterkiste"}),
    (v.Products,    {"staging_raw_id_sk": 1, "ProductID": 1, "ProductName": "Chai", "SupplierID": 1,
                     "CategoryID": 1, "UnitPrice": Decimal("18"), "UnitsInStock": 39, "UnitsOnOrder": 0,
                     "ReorderLevel": 10, "Discontinued": False}),
    (v.Region,      {"staging_raw_id_sk": 1, "RegionID": 1, "RegionDescription": "Eastern   "}),
    (v.Shippers,    {"staging_raw_id_sk": 1, "ShipperID": 1, "CompanyName": "Speedy Express"}),
    (v.Suppliers,   {"staging_raw_id_sk": 1, "SupplierID": 1, "CompanyName": "Exotic Liquids"}),
    (v.Territories, {"staging_raw_id_sk": 1, "TerritoryID": "01581", "TerritoryDescription": "Westboro",
                     "RegionID": 1}),
])
def test_valid_records_are_accepted(model, row):
    model.model_validate(row)   # raises if invalid


def test_valid_order_detail_order_and_employee_are_accepted(valid_order_detail, valid_order, valid_employee):
    v.OrderDetails.model_validate(valid_order_detail)
    v.Orders.model_validate(valid_order)
    v.Employees.model_validate(valid_employee)


def test_extra_columns_are_ignored():
    v.Shippers.model_validate({"staging_raw_id_sk": 1, "ShipperID": 1, "CompanyName": "X", "Phone": "123"})


# ---------- wrong data types are rejected (strict mode) ----------
@pytest.mark.parametrize("field, bad_value", [
    ("OrderID", "10248"),          # string instead of int: strict mode does not convert
    ("Quantity", 12.0),            # float instead of int
    ("UnitPrice", "14.00"),        # string instead of Decimal
    ("Discount", "0.1"),           # string instead of float
])
def test_wrong_types_are_rejected(valid_order_detail, field, bad_value):
    row = {**valid_order_detail, field: bad_value}
    with pytest.raises(ValidationError) as exc:
        v.OrderDetails.model_validate(row)
    assert exc.value.errors()[0]["loc"] == (field,)


# ---------- missing (NULL) keys are rejected ----------
@pytest.mark.parametrize("model, row, key", [
    (v.Categories,   {"staging_raw_id_sk": 1, "CategoryID": None, "CategoryName": "X"}, "CategoryID"),
    (v.Customers,    {"staging_raw_id_sk": 1, "CustomerID": None, "CompanyName": "X"}, "CustomerID"),
    (v.Territories,  {"staging_raw_id_sk": 1, "TerritoryID": None, "TerritoryDescription": "X", "RegionID": 1},
     "TerritoryID"),
    (v.OrderDetails, {"staging_raw_id_sk": 1, "OrderID": 1, "ProductID": None, "UnitPrice": Decimal("1"),
                      "Quantity": 1, "Discount": 0.0}, "ProductID"),
])
def test_missing_keys_are_rejected(model, row, key):
    with pytest.raises(ValidationError) as exc:
        model.model_validate(row)
    assert (key,) in [e["loc"] for e in exc.value.errors()]


# ---------- out-of-range values are rejected ----------
@pytest.mark.parametrize("field, bad_value", [
    ("UnitPrice", Decimal("0")),       # must be > 0
    ("UnitPrice", Decimal("-5")),
    ("Quantity", 0),                   # must be > 0
    ("Discount", -0.1),                # must be in [0, 1]
    ("Discount", 1.5),
    ("OrderID", 0),                    # ids must be > 0
])
def test_order_detail_out_of_range_values_are_rejected(valid_order_detail, field, bad_value):
    with pytest.raises(ValidationError):
        v.OrderDetails.model_validate({**valid_order_detail, field: bad_value})


@pytest.mark.parametrize("discount", [0.0, 1.0])
def test_discount_bounds_are_inclusive(valid_order_detail, discount):
    v.OrderDetails.model_validate({**valid_order_detail, "Discount": discount})


@pytest.mark.parametrize("customer_id", ["ALF", "ALFKIX", "   "])
def test_customer_id_must_be_exactly_five_characters(customer_id):
    with pytest.raises(ValidationError):
        v.Customers.model_validate({"staging_raw_id_sk": 1, "CustomerID": customer_id, "CompanyName": "X"})


def test_blank_padded_text_counts_as_empty():
    with pytest.raises(ValidationError):
        v.Region.model_validate({"staging_raw_id_sk": 1, "RegionID": 1, "RegionDescription": "     "})


# ---------- date rules ----------
def test_order_shipped_before_order_date_is_rejected(valid_order):
    row = {**valid_order, "ShippedDate": valid_order["OrderDate"] - timedelta(days=1)}
    with pytest.raises(ValidationError, match="ShippedDate is before OrderDate"):
        v.Orders.model_validate(row)


def test_order_required_before_order_date_is_rejected(valid_order):
    row = {**valid_order, "RequiredDate": valid_order["OrderDate"] - timedelta(days=1)}
    with pytest.raises(ValidationError, match="RequiredDate is before OrderDate"):
        v.Orders.model_validate(row)


def test_unshipped_order_is_accepted(valid_order):
    v.Orders.model_validate({**valid_order, "ShippedDate": None})


def test_employee_born_after_hire_is_rejected(valid_employee):
    row = {**valid_employee, "BirthDate": datetime(1995, 1, 1)}
    with pytest.raises(ValidationError, match="BirthDate must be before HireDate"):
        v.Employees.model_validate(row)


def test_employee_hired_in_the_future_is_rejected(valid_employee):
    row = {**valid_employee, "HireDate": datetime.now() + timedelta(days=30)}
    with pytest.raises(ValidationError, match="HireDate is in the future"):
        v.Employees.model_validate(row)


# ---------- validate_rows / find_duplicate_keys ----------
def test_validate_rows_reports_one_error_per_failed_field(valid_order_detail):
    bad = {**valid_order_detail, "staging_raw_id_sk": 2, "UnitPrice": Decimal("-5"), "Quantity": 0, "Discount": 1.5}
    errors = v.validate_rows([valid_order_detail, bad], v.OrderDetails)
    assert {e["field_name"] for e in errors} == {"UnitPrice", "Quantity", "Discount"}
    assert all(e["staging_raw_id"] == 2 for e in errors)


def test_validate_rows_row_level_error_has_no_field_name(valid_order):
    bad = {**valid_order, "ShippedDate": datetime(1990, 1, 1)}
    errors = v.validate_rows([bad], v.Orders)
    assert errors[0]["field_name"] is None


def test_validate_rows_returns_empty_list_for_clean_rows(valid_order_detail):
    assert v.validate_rows([valid_order_detail], v.OrderDetails) == []


def test_find_duplicate_keys_flags_every_copy():
    rows = [{"staging_raw_id_sk": 1, "OrderID": 1, "ProductID": 11},
            {"staging_raw_id_sk": 2, "OrderID": 1, "ProductID": 11},
            {"staging_raw_id_sk": 3, "OrderID": 1, "ProductID": 12}]
    errors = v.find_duplicate_keys(rows, ("OrderID", "ProductID"))
    assert sorted(e["staging_raw_id"] for e in errors) == [1, 2]
    assert all("Duplicate key" in e["error_message"] for e in errors)


def test_find_duplicate_keys_ignores_missing_keys():
    rows = [{"staging_raw_id_sk": 1, "CategoryID": None}, {"staging_raw_id_sk": 2, "CategoryID": None}]
    assert v.find_duplicate_keys(rows, ("CategoryID",)) == []


def test_every_staging_table_has_a_model():
    from pipeline_dimensional_data import config
    assert set(config.STAGING_TABLES.values()) == set(v.STAGING_MODELS)
