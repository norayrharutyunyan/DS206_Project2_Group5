"""Pydantic models and checks for staging rows, run right after staging ingestion."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

class StagingModel(BaseModel):
    """Settings shared by every staging model."""
    model_config = ConfigDict(strict=True, extra="ignore", str_strip_whitespace=True)
    staging_raw_id_sk: int

class Categories(StagingModel):
    CategoryID: int = Field(gt=0)
    CategoryName: str = Field(min_length=1)

class Employees(StagingModel):
    EmployeeID: int = Field(gt=0)
    LastName: str = Field(min_length=1)
    FirstName: str = Field(min_length=1)
    BirthDate: Optional[datetime] = None
    HireDate: Optional[datetime] = None
    ReportsTo: Optional[int] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def check_dates(self):
        if self.BirthDate is not None and self.HireDate is not None and self.BirthDate >= self.HireDate:
            raise ValueError("BirthDate must be before HireDate")
        if self.HireDate is not None and self.HireDate > datetime.now():
            raise ValueError("HireDate is in the future")
        return self

class OrderDetails(StagingModel):
    OrderID: int = Field(gt=0)
    ProductID: int = Field(gt=0)
    UnitPrice: Decimal = Field(gt=0)
    Quantity: int = Field(gt=0)
    Discount: float = Field(ge=0, le=1)


class Orders(StagingModel):
    OrderID: int = Field(gt=0)
    CustomerID: str = Field(min_length=5, max_length=5)
    EmployeeID: int = Field(gt=0)
    OrderDate: datetime
    RequiredDate: Optional[datetime] = None
    ShippedDate: Optional[datetime] = None
    ShipVia: int = Field(gt=0)
    Freight: Optional[Decimal] = Field(default=None, ge=0)
    TerritoryID: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_dates(self):
        if self.RequiredDate is not None and self.RequiredDate < self.OrderDate:
            raise ValueError("RequiredDate is before OrderDate")
        if self.ShippedDate is not None and self.ShippedDate < self.OrderDate:
            raise ValueError("ShippedDate is before OrderDate")
        return self

class Customers(StagingModel):
    CustomerID: str = Field(min_length=5, max_length=5)
    CompanyName: str = Field(min_length=1)


class Products(StagingModel):
    ProductID: int = Field(gt=0)
    ProductName: str = Field(min_length=1)
    SupplierID: int = Field(gt=0)
    CategoryID: int = Field(gt=0)
    UnitPrice: Optional[Decimal] = Field(default=None, ge=0)
    UnitsInStock: Optional[int] = Field(default=None, ge=0)
    UnitsOnOrder: Optional[int] = Field(default=None, ge=0)
    ReorderLevel: Optional[int] = Field(default=None, ge=0)
    Discontinued: bool


class Region(StagingModel):
    RegionID: int = Field(gt=0)
    RegionDescription: str = Field(min_length=1)


class Shippers(StagingModel):
    ShipperID: int = Field(gt=0)
    CompanyName: str = Field(min_length=1)


class Suppliers(StagingModel):
    SupplierID: int = Field(gt=0)
    CompanyName: str = Field(min_length=1)


class Territories(StagingModel):
    TerritoryID: str = Field(min_length=1)
    TerritoryDescription: str = Field(min_length=1)
    RegionID: int = Field(gt=0)


STAGING_MODELS = {
    "staging_raw_Categories":   (Categories,   ("CategoryID",)),
    "staging_raw_Customers":    (Customers,    ("CustomerID",)),
    "staging_raw_Employees":    (Employees,    ("EmployeeID",)),
    "staging_raw_OrderDetails": (OrderDetails, ("OrderID", "ProductID")),
    "staging_raw_Orders":       (Orders,       ("OrderID",)),
    "staging_raw_Products":     (Products,     ("ProductID",)),
    "staging_raw_Region":       (Region,       ("RegionID",)),
    "staging_raw_Shippers":     (Shippers,     ("ShipperID",)),
    "staging_raw_Suppliers":    (Suppliers,    ("SupplierID",)),
    "staging_raw_Territories":  (Territories,  ("TerritoryID",)),
}


def validate_rows(rows: list, model) -> list:
    """Validate each row (a dict) against the model; return one error dict per failed field."""
    errors = []
    for row in rows:
        try:
            model.model_validate(row)
        except ValidationError as exc:
            for err in exc.errors():
                field = ".".join(str(part) for part in err["loc"]) or None
                errors.append({
                    "staging_raw_id": row["staging_raw_id_sk"],
                    "field_name": field,
                    "error_message": err["msg"],
                })
    return errors


def find_duplicate_keys(rows: list, key_columns: tuple) -> list:
    """Return one error per row whose key appears more than once (all copies are quarantined)."""
    ids_by_key = defaultdict(list)
    for row in rows:
        key = tuple(row[col] for col in key_columns)
        if any(value is None for value in key):
            continue  # a missing key is already reported by the model
        ids_by_key[key].append(row["staging_raw_id_sk"])

    errors = []
    for key, ids in ids_by_key.items():
        if len(ids) > 1:
            for staging_raw_id in ids:
                errors.append({
                    "staging_raw_id": staging_raw_id,
                    "field_name": None,
                    "error_message": f"Duplicate key {dict(zip(key_columns, key))} in {len(ids)} rows",
                })
    return errors


