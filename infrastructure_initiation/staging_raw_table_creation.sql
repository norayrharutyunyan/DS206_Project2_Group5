/*
    DS 206 - Group Project 2 - Group 5
    File: infrastructure_initiation/staging_raw_table_creation.sql
    Purpose: Create one staging raw table per source table (Table 1).

    Design notes
    - Every table has staging_raw_id_sk (IDENTITY) as its own primary key.
    - Source columns are kept NULLable and without FK constraints on purpose:
      staging must accept the raw data as-is, so that bad rows can be caught by
      the Pydantic validators (validators.py) and routed to fact_error, instead
      of failing the load.
    - Column names and types follow the sheets in raw_data_source.xlsx.
    - loaded_date says which load slice a row belongs to:
        * staging_raw_Orders / staging_raw_OrderDetails: the order date. These two tables are refreshed by
          date window: DELETE ... WHERE loaded_date BETWEEN start_date AND end_date, then re-insert that window.
        * all other (reference) tables: the date of the run. They are always fully reloaded (TRUNCATE),
          because the dimensions need the complete source to detect changes and deletes.
    - Safe to re-run: each table is only created if it does not exist yet.
*/

USE ORDER_DDS;
GO

-- Categories (PK: CategoryID)
IF OBJECT_ID(N'dbo.staging_raw_Categories', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Categories (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    CategoryID          INT            NULL,
    CategoryName        NVARCHAR(15)   NULL,
    Description         NVARCHAR(MAX)  NULL,
    CONSTRAINT PK_staging_raw_Categories PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Customers (PK: CustomerID)
IF OBJECT_ID(N'dbo.staging_raw_Customers', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Customers (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    CustomerID          NCHAR(5)       NULL,
    CompanyName         NVARCHAR(40)   NULL,
    ContactName         NVARCHAR(30)   NULL,
    ContactTitle        NVARCHAR(30)   NULL,
    Address             NVARCHAR(60)   NULL,
    City                NVARCHAR(15)   NULL,
    Region              NVARCHAR(15)   NULL,
    PostalCode          NVARCHAR(10)   NULL,
    Country             NVARCHAR(15)   NULL,
    Phone               NVARCHAR(24)   NULL,
    Fax                 NVARCHAR(24)   NULL,
    CONSTRAINT PK_staging_raw_Customers PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Employees (PK: EmployeeID; ReportsTo -> Employees.EmployeeID)
IF OBJECT_ID(N'dbo.staging_raw_Employees', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Employees (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    EmployeeID          INT            NULL,
    LastName            NVARCHAR(20)   NULL,
    FirstName           NVARCHAR(10)   NULL,
    Title               NVARCHAR(30)   NULL,
    TitleOfCourtesy     NVARCHAR(25)   NULL,
    BirthDate           DATETIME       NULL,
    HireDate            DATETIME       NULL,
    Address             NVARCHAR(60)   NULL,
    City                NVARCHAR(15)   NULL,
    Region              NVARCHAR(15)   NULL,
    PostalCode          NVARCHAR(10)   NULL,
    Country             NVARCHAR(15)   NULL,
    HomePhone           NVARCHAR(24)   NULL,
    Extension           NVARCHAR(4)    NULL,
    Notes               NVARCHAR(MAX)  NULL,
    ReportsTo           INT            NULL,
    PhotoPath           NVARCHAR(255)  NULL,
    CONSTRAINT PK_staging_raw_Employees PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Order Details (PK: OrderID, ProductID)
IF OBJECT_ID(N'dbo.staging_raw_OrderDetails', N'U') IS NULL
CREATE TABLE dbo.staging_raw_OrderDetails (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    OrderID             INT            NULL,
    ProductID           INT            NULL,
    UnitPrice           DECIMAL(19,4)  NULL,
    Quantity            SMALLINT       NULL,
    Discount            REAL           NULL,
    CONSTRAINT PK_staging_raw_OrderDetails PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Orders (PK: OrderID)
IF OBJECT_ID(N'dbo.staging_raw_Orders', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Orders (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    OrderID             INT            NULL,
    CustomerID          NCHAR(5)       NULL,
    EmployeeID          INT            NULL,
    OrderDate           DATETIME       NULL,
    RequiredDate        DATETIME       NULL,
    ShippedDate         DATETIME       NULL,
    ShipVia             INT            NULL,
    Freight             DECIMAL(19,4)  NULL,
    ShipName            NVARCHAR(40)   NULL,
    ShipAddress         NVARCHAR(60)   NULL,
    ShipCity            NVARCHAR(15)   NULL,
    ShipRegion          NVARCHAR(15)   NULL,
    ShipPostalCode      NVARCHAR(10)   NULL,
    ShipCountry         NVARCHAR(15)   NULL,
    TerritoryID         NVARCHAR(20)   NULL,
    CONSTRAINT PK_staging_raw_Orders PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Products (PK: ProductID)
IF OBJECT_ID(N'dbo.staging_raw_Products', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Products (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    ProductID           INT            NULL,
    ProductName         NVARCHAR(40)   NULL,
    SupplierID          INT            NULL,
    CategoryID          INT            NULL,
    QuantityPerUnit     NVARCHAR(20)   NULL,
    UnitPrice           DECIMAL(19,4)  NULL,
    UnitsInStock        SMALLINT       NULL,
    UnitsOnOrder        SMALLINT       NULL,
    ReorderLevel        SMALLINT       NULL,
    Discontinued        BIT            NULL,
    CONSTRAINT PK_staging_raw_Products PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Region (PK: RegionID)
IF OBJECT_ID(N'dbo.staging_raw_Region', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Region (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    RegionID            INT            NULL,
    RegionDescription   NCHAR(50)      NULL,
    RegionCategory      NVARCHAR(20)   NULL,
    RegionImportance    NVARCHAR(20)   NULL,
    CONSTRAINT PK_staging_raw_Region PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Shippers (PK: ShipperID)
IF OBJECT_ID(N'dbo.staging_raw_Shippers', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Shippers (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    ShipperID           INT            NULL,
    CompanyName         NVARCHAR(40)   NULL,
    Phone               NVARCHAR(24)   NULL,
    CONSTRAINT PK_staging_raw_Shippers PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Suppliers (PK: SupplierID)
IF OBJECT_ID(N'dbo.staging_raw_Suppliers', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Suppliers (
    staging_raw_id_sk   INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    SupplierID          INT            NULL,
    CompanyName         NVARCHAR(40)   NULL,
    ContactName         NVARCHAR(30)   NULL,
    ContactTitle        NVARCHAR(30)   NULL,
    Address             NVARCHAR(60)   NULL,
    City                NVARCHAR(15)   NULL,
    Region              NVARCHAR(15)   NULL,
    PostalCode          NVARCHAR(10)   NULL,
    Country             NVARCHAR(15)   NULL,
    Phone               NVARCHAR(24)   NULL,
    Fax                 NVARCHAR(24)   NULL,
    HomePage            NVARCHAR(MAX)  NULL,
    CONSTRAINT PK_staging_raw_Suppliers PRIMARY KEY (staging_raw_id_sk)
);
GO

-- Territories (PK: TerritoryID; RegionID -> Region.RegionID)
IF OBJECT_ID(N'dbo.staging_raw_Territories', N'U') IS NULL
CREATE TABLE dbo.staging_raw_Territories (
    staging_raw_id_sk     INT IDENTITY(1,1) NOT NULL,
    loaded_date         DATE           NOT NULL,   -- load slice (see header)
    TerritoryID           NVARCHAR(20)   NULL,
    TerritoryDescription  NCHAR(50)      NULL,
    TerritoryCode         NVARCHAR(10)   NULL,
    RegionID              INT            NULL,
    CONSTRAINT PK_staging_raw_Territories PRIMARY KEY (staging_raw_id_sk)
);
GO
