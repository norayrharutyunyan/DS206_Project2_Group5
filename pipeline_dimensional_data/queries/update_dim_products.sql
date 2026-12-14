/*  update_dim_products.sql  -  DimProducts, SCD2 with durable key
    Tracked (new version):           UnitPrice, Supplier, Category, Discontinued
    Type 1 (overwrite current only): ProductName, QuantityPerUnit, UnitsInStock, UnitsOnOrder, ReorderLevel
    SupplierID_SK / CategoryID_SK are looked up in DimSuppliers / DimCategories (load those first).
    Identifiers: {database_name}, {schema_name}, {table_name}, {staging_table}, {dk_sequence}
    Values (?):  execution_id
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @now DATETIME2(0) = SYSDATETIME();
DECLARE @sor_sk INT = (SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
                       WHERE staging_raw_table_name = N'{staging_table}');
DECLARE @rows_read INT = (SELECT COUNT(*) FROM [{database_name}].[{schema_name}].[{staging_table}]);
DECLARE @inserted INT = 0, @updated INT = 0;
DECLARE @expired TABLE (ProductID_NK INT, ProductID_DK INT);

-- Valid (non-quarantined) staging rows with the supplier/category surrogate keys resolved
DROP TABLE IF EXISTS #src;
SELECT s.staging_raw_id_sk, s.ProductID, s.ProductName,
       s.SupplierID AS SupplierID_NK, sup.SupplierID_SK,
       s.CategoryID AS CategoryID_NK, cat.CategoryID_SK,
       s.QuantityPerUnit, s.UnitPrice, s.UnitsInStock, s.UnitsOnOrder, s.ReorderLevel, s.Discontinued
INTO   #src
FROM   [{database_name}].[{schema_name}].[{staging_table}] AS s
LEFT JOIN [{database_name}].[{schema_name}].[DimSuppliers]  AS sup ON sup.SupplierID_NK = s.SupplierID
LEFT JOIN [{database_name}].[{schema_name}].[DimCategories] AS cat ON cat.CategoryID_NK = s.CategoryID
WHERE  NOT EXISTS (
        SELECT 1
        FROM [{database_name}].[audit].[validation_errors] AS ve
        WHERE ve.execution_id   = @execution_id
          AND ve.staging_table  = N'{staging_table}'
          AND ve.staging_raw_id = s.staging_raw_id_sk
       );

-- Step 1: expire current versions whose tracked columns changed
UPDATE d
SET    d.ValidTo = @now,
       d.IsCurrent = 0
OUTPUT inserted.ProductID_NK, inserted.ProductID_DK INTO @expired
FROM   [{database_name}].[{schema_name}].[{table_name}] AS d
JOIN   #src AS s ON s.ProductID = d.ProductID_NK
WHERE  d.IsCurrent = 1
  AND  EXISTS (
        SELECT d.UnitPrice, d.SupplierID_NK, d.SupplierID_SK, d.CategoryID_NK, d.CategoryID_SK, d.Discontinued
        EXCEPT
        SELECT s.UnitPrice, s.SupplierID_NK, s.SupplierID_SK, s.CategoryID_NK, s.CategoryID_SK, s.Discontinued
       );
SET @updated += @@ROWCOUNT;

-- Step 2: a new current version for each expired product, reusing its durable key
INSERT INTO [{database_name}].[{schema_name}].[{table_name}]
       (ProductID_DK, ProductID_NK, ProductName, SupplierID_SK, SupplierID_NK, CategoryID_SK, CategoryID_NK,
        QuantityPerUnit, UnitPrice, UnitsInStock, UnitsOnOrder, ReorderLevel, Discontinued,
        ValidFrom, ValidTo, IsCurrent, SOR_SK, staging_raw_id_nk)
SELECT e.ProductID_DK, s.ProductID, s.ProductName, s.SupplierID_SK, s.SupplierID_NK, s.CategoryID_SK, s.CategoryID_NK,
       s.QuantityPerUnit, s.UnitPrice, s.UnitsInStock, s.UnitsOnOrder, s.ReorderLevel, s.Discontinued,
       @now, NULL, 1, @sor_sk, s.staging_raw_id_sk
FROM   @expired AS e
JOIN   #src AS s ON s.ProductID = e.ProductID_NK;
SET @inserted += @@ROWCOUNT;

-- Step 3: brand-new products get a new durable key; their first version is valid from 1900-01-01
INSERT INTO [{database_name}].[{schema_name}].[{table_name}]
       (ProductID_DK, ProductID_NK, ProductName, SupplierID_SK, SupplierID_NK, CategoryID_SK, CategoryID_NK,
        QuantityPerUnit, UnitPrice, UnitsInStock, UnitsOnOrder, ReorderLevel, Discontinued,
        ValidFrom, ValidTo, IsCurrent, SOR_SK, staging_raw_id_nk)
SELECT NEXT VALUE FOR [{database_name}].[{schema_name}].[{dk_sequence}] OVER (ORDER BY s.ProductID),
       s.ProductID, s.ProductName, s.SupplierID_SK, s.SupplierID_NK, s.CategoryID_SK, s.CategoryID_NK,
       s.QuantityPerUnit, s.UnitPrice, s.UnitsInStock, s.UnitsOnOrder, s.ReorderLevel, s.Discontinued,
       CAST('1900-01-01' AS DATETIME2(0)), NULL, 1, @sor_sk, s.staging_raw_id_sk
FROM   #src AS s
WHERE  NOT EXISTS (
        SELECT 1 FROM [{database_name}].[{schema_name}].[{table_name}] AS d
        WHERE d.ProductID_NK = s.ProductID
       );
SET @inserted += @@ROWCOUNT;

-- Step 4: overwrite type-1 columns on current versions
UPDATE d
SET    d.ProductName       = s.ProductName,
       d.QuantityPerUnit   = s.QuantityPerUnit,
       d.UnitsInStock      = s.UnitsInStock,
       d.UnitsOnOrder      = s.UnitsOnOrder,
       d.ReorderLevel      = s.ReorderLevel,
       d.SOR_SK            = @sor_sk,
       d.staging_raw_id_nk = s.staging_raw_id_sk
FROM   [{database_name}].[{schema_name}].[{table_name}] AS d
JOIN   #src AS s ON s.ProductID = d.ProductID_NK
WHERE  d.IsCurrent = 1
  AND  EXISTS (
        SELECT d.ProductName, d.QuantityPerUnit, d.UnitsInStock, d.UnitsOnOrder, d.ReorderLevel
        EXCEPT
        SELECT s.ProductName, s.QuantityPerUnit, s.UnitsInStock, s.UnitsOnOrder, s.ReorderLevel
       );
SET @updated += @@ROWCOUNT;

DROP TABLE IF EXISTS #src;

SELECT @rows_read AS rows_read, @inserted AS rows_inserted, @updated AS rows_updated, 0 AS rows_deleted;