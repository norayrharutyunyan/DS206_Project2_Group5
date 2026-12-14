/*  update_dim_customers.sql  -  DimCustomers, SCD2 with durable key
    Tracked (new version):           Address, City, Region, PostalCode, Country
    Type 1 (overwrite current only): CompanyName, ContactName, ContactTitle, Phone, Fax
    First version valid from 1900-01-01; new customers get a new durable key, new versions reuse it.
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
DECLARE @expired TABLE (CustomerID_NK NCHAR(5), CustomerID_DK INT);

-- Valid (non-quarantined) staging rows, used by every step below
DROP TABLE IF EXISTS #src;
SELECT s.staging_raw_id_sk, s.CustomerID, s.CompanyName, s.ContactName, s.ContactTitle,
       s.Address, s.City, s.Region, s.PostalCode, s.Country, s.Phone, s.Fax
INTO   #src
FROM   [{database_name}].[{schema_name}].[{staging_table}] AS s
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
OUTPUT inserted.CustomerID_NK, inserted.CustomerID_DK INTO @expired
FROM   [{database_name}].[{schema_name}].[{table_name}] AS d
JOIN   #src AS s ON s.CustomerID = d.CustomerID_NK
WHERE  d.IsCurrent = 1
  AND  EXISTS (
        SELECT d.Address, d.City, d.Region, d.PostalCode, d.Country
        EXCEPT
        SELECT s.Address, s.City, s.Region, s.PostalCode, s.Country
       );
SET @updated += @@ROWCOUNT;

-- Step 2: a new current version for each expired customer, reusing its durable key
INSERT INTO [{database_name}].[{schema_name}].[{table_name}]
       (CustomerID_DK, CustomerID_NK, CompanyName, ContactName, ContactTitle, Address, City, Region,
        PostalCode, Country, Phone, Fax, ValidFrom, ValidTo, IsCurrent, SOR_SK, staging_raw_id_nk)
SELECT e.CustomerID_DK, s.CustomerID, s.CompanyName, s.ContactName, s.ContactTitle, s.Address, s.City,
       s.Region, s.PostalCode, s.Country, s.Phone, s.Fax, @now, NULL, 1, @sor_sk, s.staging_raw_id_sk
FROM   @expired AS e
JOIN   #src AS s ON s.CustomerID = e.CustomerID_NK;
SET @inserted += @@ROWCOUNT;

-- Step 3: brand-new customers get a new durable key; their first version is valid from 1900-01-01
INSERT INTO [{database_name}].[{schema_name}].[{table_name}]
       (CustomerID_DK, CustomerID_NK, CompanyName, ContactName, ContactTitle, Address, City, Region,
        PostalCode, Country, Phone, Fax, ValidFrom, ValidTo, IsCurrent, SOR_SK, staging_raw_id_nk)
SELECT NEXT VALUE FOR [{database_name}].[{schema_name}].[{dk_sequence}] OVER (ORDER BY s.CustomerID),
       s.CustomerID, s.CompanyName, s.ContactName, s.ContactTitle, s.Address, s.City, s.Region,
       s.PostalCode, s.Country, s.Phone, s.Fax,
       CAST('1900-01-01' AS DATETIME2(0)), NULL, 1, @sor_sk, s.staging_raw_id_sk
FROM   #src AS s
WHERE  NOT EXISTS (
        SELECT 1 FROM [{database_name}].[{schema_name}].[{table_name}] AS d
        WHERE d.CustomerID_NK = s.CustomerID
       );
SET @inserted += @@ROWCOUNT;

-- Step 4: overwrite type-1 columns on current versions
UPDATE d
SET    d.CompanyName       = s.CompanyName,
       d.ContactName       = s.ContactName,
       d.ContactTitle      = s.ContactTitle,
       d.Phone             = s.Phone,
       d.Fax               = s.Fax,
       d.SOR_SK            = @sor_sk,
       d.staging_raw_id_nk = s.staging_raw_id_sk
FROM   [{database_name}].[{schema_name}].[{table_name}] AS d
JOIN   #src AS s ON s.CustomerID = d.CustomerID_NK
WHERE  d.IsCurrent = 1
  AND  EXISTS (
        SELECT d.CompanyName, d.ContactName, d.ContactTitle, d.Phone, d.Fax
        EXCEPT
        SELECT s.CompanyName, s.ContactName, s.ContactTitle, s.Phone, s.Fax
       );
SET @updated += @@ROWCOUNT;

DROP TABLE IF EXISTS #src;

SELECT @rows_read AS rows_read, @inserted AS rows_inserted, @updated AS rows_updated, 0 AS rows_deleted;