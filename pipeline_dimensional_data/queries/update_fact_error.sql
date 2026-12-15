/*  update_fact_error.sql  -  fact_error: VALID order lines that could not enter FactOrders
    Reasons: order header not found, or a dimension key (customer, employee, product, shipper, territory)
    not found. Lines that failed Pydantic validation are NOT copied here: they stay in staging and are
    recorded in audit.validation_errors.
    Window: the staging slices whose loaded_date is in [start_date, end_date], same as update_fact.sql.
    Re-runnable: the window's existing error rows are deleted first, then re-inserted, so only current
    problems remain. Lines without an order header (no order date) are refreshed on every run.
    Identifiers: {database_name}, {schema_name}, {table_name}
    Values (?):  execution_id, start_date, end_date
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @start_date DATE = ?;
DECLARE @end_date DATE = ?;
DECLARE @end_exclusive DATE = DATEADD(DAY, 1, @end_date);
DECLARE @sor_sk INT = (SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
                       WHERE staging_raw_table_name = N'staging_raw_OrderDetails');
DECLARE @deleted INT, @inserted INT;

-- Valid (non-quarantined) order lines of the window, with their keys looked up
DROP TABLE IF EXISTS #lines;
SELECT od.staging_raw_id_sk AS od_staging_id,
       od.OrderID, od.ProductID, od.UnitPrice, od.Quantity, od.Discount,
       o.OrderID AS order_found, o.CustomerID, o.EmployeeID, o.ShipVia, o.TerritoryID,
       o.OrderDate, o.RequiredDate, o.ShippedDate, o.Freight,
       c.CustomerID_SK, e.EmployeeID_SK, p.ProductID_SK, sh.ShipperID_SK, t.TerritoryID_SK
INTO   #lines
FROM   [{database_name}].[{schema_name}].[staging_raw_OrderDetails] AS od
LEFT JOIN [{database_name}].[{schema_name}].[staging_raw_Orders]    AS o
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

-- Step 1: remove this window's old error rows (only current problems should remain)
DELETE FROM [{database_name}].[{schema_name}].[{table_name}]
WHERE  OrderDate IS NULL
   OR  (OrderDate >= @start_date AND OrderDate < @end_exclusive);
SET @deleted = @@ROWCOUNT;

-- Step 2: insert every valid line that cannot enter the fact table, with all its reasons
INSERT INTO [{database_name}].[{schema_name}].[{table_name}]
       (OrderID_NK, ProductID_NK, CustomerID_NK, EmployeeID_NK, ShipperID_NK, TerritoryID_NK,
        CustomerID_SK, EmployeeID_SK, ProductID_SK, ShipperID_SK, TerritoryID_SK,
        OrderDate, RequiredDate, ShippedDate, Freight, UnitPrice, Quantity, Discount,
        error_reason, SOR_SK, staging_raw_id)
SELECT l.OrderID, l.ProductID, l.CustomerID, l.EmployeeID, l.ShipVia, l.TerritoryID,
       l.CustomerID_SK, l.EmployeeID_SK, l.ProductID_SK, l.ShipperID_SK, l.TerritoryID_SK,
       l.OrderDate, l.RequiredDate, l.ShippedDate, l.Freight, l.UnitPrice, l.Quantity, l.Discount,
       LEFT(CONCAT_WS(N'; ',
            CASE WHEN l.order_found IS NULL THEN N'order not found' END,
            CASE WHEN l.order_found IS NOT NULL AND l.CustomerID_SK  IS NULL THEN N'customer not found' END,
            CASE WHEN l.order_found IS NOT NULL AND l.EmployeeID_SK  IS NULL THEN N'employee not found' END,
            CASE WHEN l.ProductID_SK IS NULL THEN N'product not found' END,
            CASE WHEN l.order_found IS NOT NULL AND l.ShipperID_SK   IS NULL THEN N'shipper not found' END,
            CASE WHEN l.order_found IS NOT NULL AND l.TerritoryID_SK IS NULL THEN N'territory not found' END
       ), 500),
       @sor_sk, l.od_staging_id
FROM   #lines AS l
WHERE  l.order_found IS NULL
   OR  l.CustomerID_SK IS NULL OR l.EmployeeID_SK IS NULL OR l.ProductID_SK IS NULL
   OR  l.ShipperID_SK  IS NULL OR l.TerritoryID_SK IS NULL;
SET @inserted = @@ROWCOUNT;

DROP TABLE IF EXISTS #lines;

SELECT @rows_read AS rows_read, @inserted AS rows_inserted, 0 AS rows_updated, @deleted AS rows_deleted;
