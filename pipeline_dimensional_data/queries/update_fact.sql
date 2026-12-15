/*  update_fact.sql  -  FactOrders, accumulating snapshot (one row per order line), loaded with MERGE
    Window: the staging slices whose loaded_date (= order date) is in [start_date, end_date] (both inclusive).
    A later change to an order (e.g. ShippedDate filled in) is picked up by re-running that order's window.
    SCD2 dimensions (Customers, Products): version valid on OrderDate, plus durable key
    Other dimensions: matched by natural key
    Lines that failed validation stay in staging (quarantined); lines with a missing dimension key are
    skipped here and recorded by update_fact_error.sql.
    Identifiers: {database_name}, {schema_name}, {table_name}
    Values (?):  execution_id, start_date, end_date
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @start_date DATE = ?;
DECLARE @end_date DATE = ?;
DECLARE @sor_sk INT = (SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
                       WHERE staging_raw_table_name = N'staging_raw_OrderDetails');
DECLARE @changes TABLE (merge_action NVARCHAR(10));

-- Valid order lines of the window, with every dimension key looked up
DROP TABLE IF EXISTS #lines;
SELECT od.staging_raw_id_sk, od.OrderID, od.ProductID, od.UnitPrice, od.Quantity, od.Discount,
       o.OrderDate, o.RequiredDate, o.ShippedDate, o.Freight, o.ShipName, o.ShipAddress, o.ShipCity,
       o.ShipRegion, o.ShipPostalCode, o.ShipCountry,
       c.CustomerID_SK, c.CustomerID_DK, e.EmployeeID_SK, p.ProductID_SK, p.ProductID_DK,
       sh.ShipperID_SK, t.TerritoryID_SK
INTO   #lines
FROM   [{database_name}].[{schema_name}].[staging_raw_OrderDetails] AS od
JOIN   [{database_name}].[{schema_name}].[staging_raw_Orders]       AS o
       ON o.OrderID = od.OrderID
      AND o.loaded_date BETWEEN @start_date AND @end_date
LEFT JOIN [{database_name}].[{schema_name}].[DimCustomers]   AS c
       ON c.CustomerID_NK = o.CustomerID
      AND c.ValidFrom <= o.OrderDate AND (c.ValidTo > o.OrderDate OR c.ValidTo IS NULL)
LEFT JOIN [{database_name}].[{schema_name}].[DimEmployees]   AS e  ON e.EmployeeID_NK = o.EmployeeID
LEFT JOIN [{database_name}].[{schema_name}].[DimProducts]    AS p
       ON p.ProductID_NK = od.ProductID
      AND p.ValidFrom <= o.OrderDate AND (p.ValidTo > o.OrderDate OR p.ValidTo IS NULL)
LEFT JOIN [{database_name}].[{schema_name}].[DimShippers]    AS sh ON sh.ShipperID_NK = o.ShipVia
LEFT JOIN [{database_name}].[{schema_name}].[DimTerritories] AS t  ON t.TerritoryID_NK = o.TerritoryID
WHERE  od.loaded_date BETWEEN @start_date AND @end_date
  AND  NOT EXISTS (SELECT 1 FROM [{database_name}].[audit].[validation_errors] AS ve
                   WHERE ve.execution_id = @execution_id
                     AND ve.staging_table = N'staging_raw_OrderDetails'
                     AND ve.staging_raw_id = od.staging_raw_id_sk)
  AND  NOT EXISTS (SELECT 1 FROM [{database_name}].[audit].[validation_errors] AS ve
                   WHERE ve.execution_id = @execution_id
                     AND ve.staging_table = N'staging_raw_Orders'
                     AND ve.staging_raw_id = o.staging_raw_id_sk);

DECLARE @rows_read INT = (SELECT COUNT(*) FROM #lines);

MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING (
    SELECT * FROM #lines
    WHERE CustomerID_SK IS NOT NULL AND EmployeeID_SK IS NOT NULL AND ProductID_SK IS NOT NULL
      AND ShipperID_SK  IS NOT NULL AND TerritoryID_SK IS NOT NULL
) AS src
ON tgt.OrderID_NK = src.OrderID AND tgt.ProductID_NK = src.ProductID
WHEN MATCHED AND EXISTS (
        SELECT tgt.CustomerID_SK, tgt.CustomerID_DK, tgt.EmployeeID_SK, tgt.ProductID_SK, tgt.ProductID_DK,
               tgt.ShipperID_SK, tgt.TerritoryID_SK, tgt.OrderDate, tgt.RequiredDate, tgt.ShippedDate,
               tgt.Freight, tgt.ShipName, tgt.ShipAddress, tgt.ShipCity, tgt.ShipRegion, tgt.ShipPostalCode,
               tgt.ShipCountry, tgt.UnitPrice, tgt.Quantity, tgt.Discount
        EXCEPT
        SELECT src.CustomerID_SK, src.CustomerID_DK, src.EmployeeID_SK, src.ProductID_SK, src.ProductID_DK,
               src.ShipperID_SK, src.TerritoryID_SK, src.OrderDate, src.RequiredDate, src.ShippedDate,
               src.Freight, src.ShipName, src.ShipAddress, src.ShipCity, src.ShipRegion, src.ShipPostalCode,
               src.ShipCountry, src.UnitPrice, src.Quantity, src.Discount
    ) THEN
    UPDATE SET tgt.CustomerID_SK = src.CustomerID_SK,   tgt.CustomerID_DK = src.CustomerID_DK,
               tgt.EmployeeID_SK = src.EmployeeID_SK,   tgt.ProductID_SK  = src.ProductID_SK,
               tgt.ProductID_DK  = src.ProductID_DK,    tgt.ShipperID_SK  = src.ShipperID_SK,
               tgt.TerritoryID_SK = src.TerritoryID_SK,
               tgt.OrderDate     = src.OrderDate,       tgt.RequiredDate  = src.RequiredDate,
               tgt.ShippedDate   = src.ShippedDate,     tgt.Freight       = src.Freight,
               tgt.ShipName      = src.ShipName,        tgt.ShipAddress   = src.ShipAddress,
               tgt.ShipCity      = src.ShipCity,        tgt.ShipRegion    = src.ShipRegion,
               tgt.ShipPostalCode = src.ShipPostalCode, tgt.ShipCountry   = src.ShipCountry,
               tgt.UnitPrice     = src.UnitPrice,       tgt.Quantity      = src.Quantity,
               tgt.Discount      = src.Discount,
               tgt.SnapshotDate  = SYSDATETIME(),
               tgt.SOR_SK        = @sor_sk,             tgt.staging_raw_id_sk = src.staging_raw_id_sk
WHEN NOT MATCHED BY TARGET THEN
    INSERT (OrderID_NK, ProductID_NK, CustomerID_DK, ProductID_DK, CustomerID_SK, EmployeeID_SK, ProductID_SK,
            ShipperID_SK, TerritoryID_SK, OrderDate, RequiredDate, ShippedDate, Freight, ShipName, ShipAddress,
            ShipCity, ShipRegion, ShipPostalCode, ShipCountry, UnitPrice, Quantity, Discount,
            SOR_SK, staging_raw_id_sk)
    VALUES (src.OrderID, src.ProductID, src.CustomerID_DK, src.ProductID_DK, src.CustomerID_SK, src.EmployeeID_SK,
            src.ProductID_SK, src.ShipperID_SK, src.TerritoryID_SK, src.OrderDate, src.RequiredDate,
            src.ShippedDate, src.Freight, src.ShipName, src.ShipAddress, src.ShipCity, src.ShipRegion,
            src.ShipPostalCode, src.ShipCountry, src.UnitPrice, src.Quantity, src.Discount,
            @sor_sk, src.staging_raw_id_sk)
OUTPUT $action INTO @changes;

DROP TABLE IF EXISTS #lines;

SELECT
    @rows_read                                          AS rows_read,
    COUNT(CASE WHEN merge_action = 'INSERT' THEN 1 END) AS rows_inserted,
    COUNT(CASE WHEN merge_action = 'UPDATE' THEN 1 END) AS rows_updated,
    0                                                   AS rows_deleted
FROM @changes;
