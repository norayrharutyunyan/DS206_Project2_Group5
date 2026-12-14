/*
    DS 206 - Group Project 2 - Group 5
    File: infrastructure_initiation/dimensional_db_table_creation.sql
    Purpose: Create sequences, Dim_SOR, dimension tables, FactOrders,
             fact_error and the audit schema tables in ORDER_DDS.

    Group 5 variations (Table 3 of the project description)
        DimCategories   SCD1
        DimCustomers    SCD2
        DimEmployees    SCD1 with delete
        DimProducts     SCD2
        DimRegion       SCD4
        DimShippers     SCD1 with delete
        DimSuppliers    SCD3 with delete (one attribute, current and prior)
        DimTerritories  SCD4
        FactOrders      SNAPSHOT

    Conventions
    - <Entity>ID_SK : surrogate key, filled from a SEQUENCE (one per dimension).
    - <Entity>ID_NK : natural (business) key from the source system.
    - <Entity>ID_DK : durable key (SCD2 dimensions only). Same value for every
                      version of one entity; assigned by the update script from
                      its own SEQUENCE (new entity -> next value, new version -> reuse).
    - SOR_SK        : FK to Dim_SOR, i.e. which staging raw table the row came from.
    - staging_raw_id_nk : the staging_raw_id_sk of the source row in that staging table.
    - "with delete" : rows missing from the source are soft-deleted (IsDeleted = 1,
                      DeletedDate set), so FactOrders foreign keys never break.
    - SCD4          : the main table holds the current row only; every version
                      (including the current one) is written to <Dim>_History.

    Safe to re-run: every object is only created if it does not exist yet.
*/

USE ORDER_DDS;
GO

-- Required for the filtered unique indexes below (sqlcmd defaults QUOTED_IDENTIFIER to OFF)
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

/* =========================================================================
   1. AUDIT SCHEMA
   ========================================================================= */
IF SCHEMA_ID(N'audit') IS NULL
    EXEC (N'CREATE SCHEMA audit;');
GO

/* =========================================================================
   2. SEQUENCES (surrogate keys of the dimensions)
   ========================================================================= */
IF OBJECT_ID(N'dbo.seq_DimCategories', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimCategories  AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimCustomers', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimCustomers   AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimEmployees', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimEmployees   AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimProducts', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimProducts    AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimRegion', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimRegion      AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimShippers', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimShippers    AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimSuppliers', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimSuppliers   AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimTerritories', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimTerritories AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimCustomers_DK', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimCustomers_DK AS INT START WITH 1 INCREMENT BY 1;
IF OBJECT_ID(N'dbo.seq_DimProducts_DK', N'SO') IS NULL
    CREATE SEQUENCE dbo.seq_DimProducts_DK  AS INT START WITH 1 INCREMENT BY 1;
GO

/* =========================================================================
   3. Dim_SOR (system of record = staging raw table names)
   ========================================================================= */
IF OBJECT_ID(N'dbo.Dim_SOR', N'U') IS NULL
CREATE TABLE dbo.Dim_SOR (
    SOR_SK                  INT IDENTITY(1,1) NOT NULL,
    staging_raw_table_name  NVARCHAR(128)     NOT NULL,
    CONSTRAINT PK_Dim_SOR PRIMARY KEY (SOR_SK),
    CONSTRAINT UQ_Dim_SOR_table_name UNIQUE (staging_raw_table_name)
);
GO

-- Register every staging raw table once (idempotent)
INSERT INTO dbo.Dim_SOR (staging_raw_table_name)
SELECT v.name
FROM (VALUES
    (N'staging_raw_Categories'),
    (N'staging_raw_Customers'),
    (N'staging_raw_Employees'),
    (N'staging_raw_OrderDetails'),
    (N'staging_raw_Orders'),
    (N'staging_raw_Products'),
    (N'staging_raw_Region'),
    (N'staging_raw_Shippers'),
    (N'staging_raw_Suppliers'),
    (N'staging_raw_Territories')
) AS v(name)
WHERE NOT EXISTS (SELECT 1 FROM dbo.Dim_SOR s WHERE s.staging_raw_table_name = v.name);
GO

/* =========================================================================
   4. DIMENSIONS
   ========================================================================= */

-- DimCategories : SCD1 (overwrite in place)
IF OBJECT_ID(N'dbo.DimCategories', N'U') IS NULL
CREATE TABLE dbo.DimCategories (
    CategoryID_SK       INT NOT NULL
        CONSTRAINT DF_DimCategories_SK DEFAULT (NEXT VALUE FOR dbo.seq_DimCategories),
    CategoryID_NK       INT            NOT NULL,
    CategoryName        NVARCHAR(15)   NOT NULL,
    Description         NVARCHAR(MAX)  NULL,
    SOR_SK              INT            NOT NULL,
    staging_raw_id_nk   INT            NOT NULL,
    CONSTRAINT PK_DimCategories PRIMARY KEY (CategoryID_SK),
    CONSTRAINT UQ_DimCategories_NK UNIQUE (CategoryID_NK),
    CONSTRAINT FK_DimCategories_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

-- DimSuppliers : SCD3 with delete (tracked attribute: ContactName, current + prior)
IF OBJECT_ID(N'dbo.DimSuppliers', N'U') IS NULL
CREATE TABLE dbo.DimSuppliers (
    SupplierID_SK         INT NOT NULL
        CONSTRAINT DF_DimSuppliers_SK DEFAULT (NEXT VALUE FOR dbo.seq_DimSuppliers),
    SupplierID_NK         INT            NOT NULL,
    CompanyName           NVARCHAR(40)   NOT NULL,
    ContactName_Current   NVARCHAR(30)   NULL,
    ContactName_Prior     NVARCHAR(30)   NULL,
    ContactName_ChangedOn DATETIME2(0)   NULL,
    ContactTitle          NVARCHAR(30)   NULL,
    Address               NVARCHAR(60)   NULL,
    City                  NVARCHAR(15)   NULL,
    Region                NVARCHAR(15)   NULL,
    PostalCode            NVARCHAR(10)   NULL,
    Country               NVARCHAR(15)   NULL,
    Phone                 NVARCHAR(24)   NULL,
    Fax                   NVARCHAR(24)   NULL,
    HomePage              NVARCHAR(MAX)  NULL,
    IsDeleted             BIT            NOT NULL CONSTRAINT DF_DimSuppliers_IsDeleted DEFAULT (0),
    DeletedDate           DATETIME2(0)   NULL,
    SOR_SK                INT            NOT NULL,
    staging_raw_id_nk     INT            NOT NULL,
    CONSTRAINT PK_DimSuppliers PRIMARY KEY (SupplierID_SK),
    CONSTRAINT UQ_DimSuppliers_NK UNIQUE (SupplierID_NK),
    CONSTRAINT FK_DimSuppliers_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

-- DimRegion : SCD4 (current table)
IF OBJECT_ID(N'dbo.DimRegion', N'U') IS NULL
CREATE TABLE dbo.DimRegion (
    RegionID_SK         INT NOT NULL
        CONSTRAINT DF_DimRegion_SK DEFAULT (NEXT VALUE FOR dbo.seq_DimRegion),
    RegionID_NK         INT            NOT NULL,
    RegionDescription   NCHAR(50)      NOT NULL,
    RegionCategory      NVARCHAR(20)   NULL,
    RegionImportance    NVARCHAR(20)   NULL,
    LastUpdated         DATETIME2(0)   NOT NULL CONSTRAINT DF_DimRegion_LastUpdated DEFAULT (SYSDATETIME()),
    SOR_SK              INT            NOT NULL,
    staging_raw_id_nk   INT            NOT NULL,
    CONSTRAINT PK_DimRegion PRIMARY KEY (RegionID_SK),
    CONSTRAINT UQ_DimRegion_NK UNIQUE (RegionID_NK),
    CONSTRAINT FK_DimRegion_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

-- DimRegion_History : SCD4 (history table)
IF OBJECT_ID(N'dbo.DimRegion_History', N'U') IS NULL
CREATE TABLE dbo.DimRegion_History (
    RegionHistory_SK    INT IDENTITY(1,1) NOT NULL,
    RegionID_SK         INT            NOT NULL,
    RegionID_NK         INT            NOT NULL,
    RegionDescription   NCHAR(50)      NOT NULL,
    RegionCategory      NVARCHAR(20)   NULL,
    RegionImportance    NVARCHAR(20)   NULL,
    ValidFrom           DATETIME2(0)   NOT NULL,
    ValidTo             DATETIME2(0)   NULL,      -- NULL = still the current version
    SOR_SK              INT            NOT NULL,
    staging_raw_id_nk   INT            NOT NULL,
    CONSTRAINT PK_DimRegion_History PRIMARY KEY (RegionHistory_SK),
    CONSTRAINT FK_DimRegion_History_Region FOREIGN KEY (RegionID_SK) REFERENCES dbo.DimRegion (RegionID_SK),
    CONSTRAINT FK_DimRegion_History_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

-- DimTerritories : SCD4 (current table)
IF OBJECT_ID(N'dbo.DimTerritories', N'U') IS NULL
CREATE TABLE dbo.DimTerritories (
    TerritoryID_SK        INT NOT NULL
        CONSTRAINT DF_DimTerritories_SK DEFAULT (NEXT VALUE FOR dbo.seq_DimTerritories),
    TerritoryID_NK        NVARCHAR(20)   NOT NULL,
    TerritoryDescription  NCHAR(50)      NOT NULL,
    TerritoryCode         NVARCHAR(10)   NULL,
    RegionID_SK           INT            NULL,
    RegionID_NK           INT            NULL,
    LastUpdated           DATETIME2(0)   NOT NULL CONSTRAINT DF_DimTerritories_LastUpdated DEFAULT (SYSDATETIME()),
    SOR_SK                INT            NOT NULL,
    staging_raw_id_nk     INT            NOT NULL,
    CONSTRAINT PK_DimTerritories PRIMARY KEY (TerritoryID_SK),
    CONSTRAINT UQ_DimTerritories_NK UNIQUE (TerritoryID_NK),
    CONSTRAINT FK_DimTerritories_Region FOREIGN KEY (RegionID_SK) REFERENCES dbo.DimRegion (RegionID_SK),
    CONSTRAINT FK_DimTerritories_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

-- DimTerritories_History : SCD4 (history table)
IF OBJECT_ID(N'dbo.DimTerritories_History', N'U') IS NULL
CREATE TABLE dbo.DimTerritories_History (
    TerritoryHistory_SK   INT IDENTITY(1,1) NOT NULL,
    TerritoryID_SK        INT            NOT NULL,
    TerritoryID_NK        NVARCHAR(20)   NOT NULL,
    TerritoryDescription  NCHAR(50)      NOT NULL,
    TerritoryCode         NVARCHAR(10)   NULL,
    RegionID_SK           INT            NULL,
    RegionID_NK           INT            NULL,
    ValidFrom             DATETIME2(0)   NOT NULL,
    ValidTo               DATETIME2(0)   NULL,    -- NULL = still the current version
    SOR_SK                INT            NOT NULL,
    staging_raw_id_nk     INT            NOT NULL,
    CONSTRAINT PK_DimTerritories_History PRIMARY KEY (TerritoryHistory_SK),
    CONSTRAINT FK_DimTerritories_History_Territory FOREIGN KEY (TerritoryID_SK) REFERENCES dbo.DimTerritories (TerritoryID_SK),
    CONSTRAINT FK_DimTerritories_History_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

-- DimShippers : SCD1 with delete
IF OBJECT_ID(N'dbo.DimShippers', N'U') IS NULL
CREATE TABLE dbo.DimShippers (
    ShipperID_SK        INT NOT NULL
        CONSTRAINT DF_DimShippers_SK DEFAULT (NEXT VALUE FOR dbo.seq_DimShippers),
    ShipperID_NK        INT            NOT NULL,
    CompanyName         NVARCHAR(40)   NOT NULL,
    Phone               NVARCHAR(24)   NULL,
    IsDeleted           BIT            NOT NULL CONSTRAINT DF_DimShippers_IsDeleted DEFAULT (0),
    DeletedDate         DATETIME2(0)   NULL,
    SOR_SK              INT            NOT NULL,
    staging_raw_id_nk   INT            NOT NULL,
    CONSTRAINT PK_DimShippers PRIMARY KEY (ShipperID_SK),
    CONSTRAINT UQ_DimShippers_NK UNIQUE (ShipperID_NK),
    CONSTRAINT FK_DimShippers_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

-- DimEmployees : SCD1 with delete (ReportsTo kept as natural key of the manager)
IF OBJECT_ID(N'dbo.DimEmployees', N'U') IS NULL
CREATE TABLE dbo.DimEmployees (
    EmployeeID_SK       INT NOT NULL
        CONSTRAINT DF_DimEmployees_SK DEFAULT (NEXT VALUE FOR dbo.seq_DimEmployees),
    EmployeeID_NK       INT            NOT NULL,
    LastName            NVARCHAR(20)   NOT NULL,
    FirstName           NVARCHAR(10)   NOT NULL,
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
    ReportsTo_NK        INT            NULL,
    ReportsTo_SK        INT            NULL,
    PhotoPath           NVARCHAR(255)  NULL,
    IsDeleted           BIT            NOT NULL CONSTRAINT DF_DimEmployees_IsDeleted DEFAULT (0),
    DeletedDate         DATETIME2(0)   NULL,
    SOR_SK              INT            NOT NULL,
    staging_raw_id_nk   INT            NOT NULL,
    CONSTRAINT PK_DimEmployees PRIMARY KEY (EmployeeID_SK),
    CONSTRAINT UQ_DimEmployees_NK UNIQUE (EmployeeID_NK),
    CONSTRAINT FK_DimEmployees_ReportsTo FOREIGN KEY (ReportsTo_SK) REFERENCES dbo.DimEmployees (EmployeeID_SK),
    CONSTRAINT FK_DimEmployees_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

-- DimCustomers : SCD2 (one row per version)
IF OBJECT_ID(N'dbo.DimCustomers', N'U') IS NULL
CREATE TABLE dbo.DimCustomers (
    CustomerID_SK       INT NOT NULL
        CONSTRAINT DF_DimCustomers_SK DEFAULT (NEXT VALUE FOR dbo.seq_DimCustomers),
    CustomerID_DK       INT            NOT NULL,
    CustomerID_NK       NCHAR(5)       NOT NULL,
    CompanyName         NVARCHAR(40)   NOT NULL,
    ContactName         NVARCHAR(30)   NULL,
    ContactTitle        NVARCHAR(30)   NULL,
    Address             NVARCHAR(60)   NULL,
    City                NVARCHAR(15)   NULL,
    Region              NVARCHAR(15)   NULL,
    PostalCode          NVARCHAR(10)   NULL,
    Country             NVARCHAR(15)   NULL,
    Phone               NVARCHAR(24)   NULL,
    Fax                 NVARCHAR(24)   NULL,
    ValidFrom           DATETIME2(0)   NOT NULL,
    ValidTo             DATETIME2(0)   NULL,      -- NULL = current version
    IsCurrent           BIT            NOT NULL CONSTRAINT DF_DimCustomers_IsCurrent DEFAULT (1),
    SOR_SK              INT            NOT NULL,
    staging_raw_id_nk   INT            NOT NULL,
    CONSTRAINT PK_DimCustomers PRIMARY KEY (CustomerID_SK),
    CONSTRAINT FK_DimCustomers_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_DimCustomers_NK_Current')
    CREATE UNIQUE INDEX UX_DimCustomers_NK_Current
        ON dbo.DimCustomers (CustomerID_NK) WHERE IsCurrent = 1;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_DimCustomers_DK_Current')
    CREATE UNIQUE INDEX UX_DimCustomers_DK_Current
        ON dbo.DimCustomers (CustomerID_DK) WHERE IsCurrent = 1;
GO

-- DimProducts : SCD2 (one row per version)
IF OBJECT_ID(N'dbo.DimProducts', N'U') IS NULL
CREATE TABLE dbo.DimProducts (
    ProductID_SK        INT NOT NULL
        CONSTRAINT DF_DimProducts_SK DEFAULT (NEXT VALUE FOR dbo.seq_DimProducts),
    ProductID_DK        INT            NOT NULL,
    ProductID_NK        INT            NOT NULL,
    ProductName         NVARCHAR(40)   NOT NULL,
    SupplierID_SK       INT            NULL,
    SupplierID_NK       INT            NULL,
    CategoryID_SK       INT            NULL,
    CategoryID_NK       INT            NULL,
    QuantityPerUnit     NVARCHAR(20)   NULL,
    UnitPrice           DECIMAL(19,4)  NULL,
    UnitsInStock        SMALLINT       NULL,
    UnitsOnOrder        SMALLINT       NULL,
    ReorderLevel        SMALLINT       NULL,
    Discontinued        BIT            NOT NULL CONSTRAINT DF_DimProducts_Discontinued DEFAULT (0),
    ValidFrom           DATETIME2(0)   NOT NULL,
    ValidTo             DATETIME2(0)   NULL,      -- NULL = current version
    IsCurrent           BIT            NOT NULL CONSTRAINT DF_DimProducts_IsCurrent DEFAULT (1),
    SOR_SK              INT            NOT NULL,
    staging_raw_id_nk   INT            NOT NULL,
    CONSTRAINT PK_DimProducts PRIMARY KEY (ProductID_SK),
    CONSTRAINT FK_DimProducts_Supplier FOREIGN KEY (SupplierID_SK) REFERENCES dbo.DimSuppliers (SupplierID_SK),
    CONSTRAINT FK_DimProducts_Category FOREIGN KEY (CategoryID_SK) REFERENCES dbo.DimCategories (CategoryID_SK),
    CONSTRAINT FK_DimProducts_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_DimProducts_NK_Current')
    CREATE UNIQUE INDEX UX_DimProducts_NK_Current
        ON dbo.DimProducts (ProductID_NK) WHERE IsCurrent = 1;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_DimProducts_DK_Current')
    CREATE UNIQUE INDEX UX_DimProducts_DK_Current
        ON dbo.DimProducts (ProductID_DK) WHERE IsCurrent = 1;
GO

/* =========================================================================
   5. FACT TABLE : FactOrders (SNAPSHOT, grain = one order line)
   ========================================================================= */
IF OBJECT_ID(N'dbo.FactOrders', N'U') IS NULL
CREATE TABLE dbo.FactOrders (
    FactOrders_SK       BIGINT IDENTITY(1,1) NOT NULL,
    OrderID_NK          INT            NOT NULL,
    ProductID_NK        INT            NOT NULL,
    CustomerID_DK       INT            NOT NULL,
    ProductID_DK        INT            NOT NULL,
    CustomerID_SK       INT            NOT NULL,
    EmployeeID_SK       INT            NOT NULL,
    ProductID_SK        INT            NOT NULL,
    ShipperID_SK        INT            NOT NULL,
    TerritoryID_SK      INT            NOT NULL,
    OrderDate           DATETIME       NOT NULL,
    RequiredDate        DATETIME       NULL,
    ShippedDate         DATETIME       NULL,
    Freight             DECIMAL(19,4)  NULL,
    ShipName            NVARCHAR(40)   NULL,
    ShipAddress         NVARCHAR(60)   NULL,
    ShipCity            NVARCHAR(15)   NULL,
    ShipRegion          NVARCHAR(15)   NULL,
    ShipPostalCode      NVARCHAR(10)   NULL,
    ShipCountry         NVARCHAR(15)   NULL,
    UnitPrice           DECIMAL(19,4)  NOT NULL,
    Quantity            SMALLINT       NOT NULL,
    Discount            REAL           NOT NULL,
    SnapshotDate        DATETIME2(0)   NOT NULL CONSTRAINT DF_FactOrders_SnapshotDate DEFAULT (SYSDATETIME()),
    SOR_SK              INT            NOT NULL,   -- staging_raw_OrderDetails
    staging_raw_id_sk   INT            NOT NULL,   -- row id in staging_raw_OrderDetails
    CONSTRAINT PK_FactOrders PRIMARY KEY (FactOrders_SK),
    CONSTRAINT UQ_FactOrders_NK UNIQUE (OrderID_NK, ProductID_NK),
    CONSTRAINT FK_FactOrders_Customer  FOREIGN KEY (CustomerID_SK)  REFERENCES dbo.DimCustomers (CustomerID_SK),
    CONSTRAINT FK_FactOrders_Employee  FOREIGN KEY (EmployeeID_SK)  REFERENCES dbo.DimEmployees (EmployeeID_SK),
    CONSTRAINT FK_FactOrders_Product   FOREIGN KEY (ProductID_SK)   REFERENCES dbo.DimProducts (ProductID_SK),
    CONSTRAINT FK_FactOrders_Shipper   FOREIGN KEY (ShipperID_SK)   REFERENCES dbo.DimShippers (ShipperID_SK),
    CONSTRAINT FK_FactOrders_Territory FOREIGN KEY (TerritoryID_SK) REFERENCES dbo.DimTerritories (TerritoryID_SK),
    CONSTRAINT FK_FactOrders_SOR       FOREIGN KEY (SOR_SK)         REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

/* =========================================================================
   6. fact_error : order lines rejected from FactOrders
      (missing / invalid natural keys). Keys are nullable on purpose.
   ========================================================================= */
IF OBJECT_ID(N'dbo.fact_error', N'U') IS NULL
CREATE TABLE dbo.fact_error (
    fact_error_SK       BIGINT IDENTITY(1,1) NOT NULL,
    OrderID_NK          INT            NULL,
    ProductID_NK        INT            NULL,
    CustomerID_NK       NCHAR(5)       NULL,
    EmployeeID_NK       INT            NULL,
    ShipperID_NK        INT            NULL,
    TerritoryID_NK      NVARCHAR(20)   NULL,
    CustomerID_SK       INT            NULL,
    EmployeeID_SK       INT            NULL,
    ProductID_SK        INT            NULL,
    ShipperID_SK        INT            NULL,
    TerritoryID_SK      INT            NULL,
    OrderDate           DATETIME       NULL,
    RequiredDate        DATETIME       NULL,
    ShippedDate         DATETIME       NULL,
    Freight             DECIMAL(19,4)  NULL,
    UnitPrice           DECIMAL(19,4)  NULL,
    Quantity            SMALLINT       NULL,
    Discount            REAL           NULL,
    error_reason        NVARCHAR(500)  NOT NULL,
    error_logged_at     DATETIME2(0)   NOT NULL CONSTRAINT DF_fact_error_logged_at DEFAULT (SYSDATETIME()),
    SOR_SK              INT            NOT NULL,
    staging_raw_id      INT            NOT NULL,   -- row id in staging_raw_OrderDetails
    CONSTRAINT PK_fact_error PRIMARY KEY (fact_error_SK),
    CONSTRAINT FK_fact_error_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
);
GO

/* =========================================================================
   7. AUDIT TABLES
   ========================================================================= */
IF OBJECT_ID(N'audit.pipeline_runs', N'U') IS NULL
CREATE TABLE audit.pipeline_runs (
    execution_id        UNIQUEIDENTIFIER NOT NULL,
    start_date_param    DATE             NULL,
    end_date_param      DATE             NULL,
    started_at          DATETIME2(3)     NOT NULL CONSTRAINT DF_pipeline_runs_started_at DEFAULT (SYSDATETIME()),
    ended_at            DATETIME2(3)     NULL,
    status              VARCHAR(10)      NOT NULL CONSTRAINT DF_pipeline_runs_status DEFAULT ('RUNNING'),
    error_message       NVARCHAR(MAX)    NULL,
    CONSTRAINT PK_pipeline_runs PRIMARY KEY (execution_id),
    CONSTRAINT CK_pipeline_runs_status CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED'))
);
GO

IF OBJECT_ID(N'audit.task_logs', N'U') IS NULL
CREATE TABLE audit.task_logs (
    task_log_id         INT IDENTITY(1,1) NOT NULL,
    execution_id        UNIQUEIDENTIFIER NOT NULL,
    task_name           NVARCHAR(128)    NOT NULL,
    source_table        NVARCHAR(256)    NULL,
    target_table        NVARCHAR(256)    NULL,
    started_at          DATETIME2(3)     NOT NULL CONSTRAINT DF_task_logs_started_at DEFAULT (SYSDATETIME()),
    ended_at            DATETIME2(3)     NULL,
    rows_read           INT              NULL,
    rows_inserted       INT              NULL,
    rows_updated        INT              NULL,
    rows_deleted        INT              NULL,
    rows_quarantined    INT              NULL,
    status              VARCHAR(10)      NOT NULL CONSTRAINT DF_task_logs_status DEFAULT ('RUNNING'),
    CONSTRAINT PK_task_logs PRIMARY KEY (task_log_id),
    CONSTRAINT FK_task_logs_pipeline_runs FOREIGN KEY (execution_id) REFERENCES audit.pipeline_runs (execution_id),
    CONSTRAINT CK_task_logs_status CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED'))
);
GO

IF OBJECT_ID(N'audit.validation_errors', N'U') IS NULL
CREATE TABLE audit.validation_errors (
    validation_error_id INT IDENTITY(1,1) NOT NULL,
    execution_id        UNIQUEIDENTIFIER NOT NULL,
    staging_table       NVARCHAR(128)    NOT NULL,
    staging_raw_id      INT              NOT NULL,
    field_name          NVARCHAR(128)    NULL,     -- NULL for row-level checks such as duplicates
    error_message       NVARCHAR(1000)   NOT NULL,
    logged_at           DATETIME2(3)     NOT NULL CONSTRAINT DF_validation_errors_logged_at DEFAULT (SYSDATETIME()),
    CONSTRAINT PK_validation_errors PRIMARY KEY (validation_error_id),
    CONSTRAINT FK_validation_errors_pipeline_runs FOREIGN KEY (execution_id) REFERENCES audit.pipeline_runs (execution_id)
);
GO