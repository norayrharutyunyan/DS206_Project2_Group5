/*  update_dim_employees.sql  -  DimEmployees, SCD1 with (soft) delete
    Step 1: MERGE staging into the dimension (Address cleaned of Excel line-break artefacts)
    Step 2: resolve ReportsTo_SK from ReportsTo_NK (manager lookup inside the dimension)
    Identifiers: {database_name}, {schema_name}, {table_name}, {staging_table}
    Values (?):  execution_id
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @sor_sk INT = (SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
                       WHERE staging_raw_table_name = N'{staging_table}');
DECLARE @rows_read INT = (SELECT COUNT(*) FROM [{database_name}].[{schema_name}].[{staging_table}]);
DECLARE @changes TABLE (merge_action NVARCHAR(10), was_deleted BIT, is_deleted BIT);

-- Step 1: SCD1 with delete
MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING (
    SELECT s.staging_raw_id_sk, s.EmployeeID, s.LastName, s.FirstName, s.Title, s.TitleOfCourtesy,
           s.BirthDate, s.HireDate,
           REPLACE(REPLACE(s.Address, N'_x000D_', N''), NCHAR(10), N' ') AS Address,
           s.City, s.Region, s.PostalCode, s.Country, s.HomePhone, s.Extension, s.Notes,
           s.ReportsTo, s.PhotoPath
    FROM [{database_name}].[{schema_name}].[{staging_table}] AS s
    WHERE NOT EXISTS (
        SELECT 1
        FROM [{database_name}].[audit].[validation_errors] AS ve
        WHERE ve.execution_id   = @execution_id
          AND ve.staging_table  = N'{staging_table}'
          AND ve.staging_raw_id = s.staging_raw_id_sk
    )
) AS src
ON tgt.EmployeeID_NK = src.EmployeeID
WHEN MATCHED AND EXISTS (
        SELECT tgt.LastName, tgt.FirstName, tgt.Title, tgt.TitleOfCourtesy, tgt.BirthDate, tgt.HireDate,
               tgt.Address, tgt.City, tgt.Region, tgt.PostalCode, tgt.Country, tgt.HomePhone,
               tgt.Extension, tgt.Notes, tgt.ReportsTo_NK, tgt.PhotoPath, tgt.IsDeleted
        EXCEPT
        SELECT src.LastName, src.FirstName, src.Title, src.TitleOfCourtesy, src.BirthDate, src.HireDate,
               src.Address, src.City, src.Region, src.PostalCode, src.Country, src.HomePhone,
               src.Extension, src.Notes, src.ReportsTo, src.PhotoPath, CAST(0 AS BIT)
    ) THEN
    UPDATE SET tgt.LastName          = src.LastName,
               tgt.FirstName         = src.FirstName,
               tgt.Title             = src.Title,
               tgt.TitleOfCourtesy   = src.TitleOfCourtesy,
               tgt.BirthDate         = src.BirthDate,
               tgt.HireDate          = src.HireDate,
               tgt.Address           = src.Address,
               tgt.City              = src.City,
               tgt.Region            = src.Region,
               tgt.PostalCode        = src.PostalCode,
               tgt.Country           = src.Country,
               tgt.HomePhone         = src.HomePhone,
               tgt.Extension         = src.Extension,
               tgt.Notes             = src.Notes,
               tgt.ReportsTo_NK      = src.ReportsTo,
               tgt.PhotoPath         = src.PhotoPath,
               tgt.IsDeleted         = 0,
               tgt.DeletedDate       = NULL,
               tgt.SOR_SK            = @sor_sk,
               tgt.staging_raw_id_nk = src.staging_raw_id_sk
WHEN NOT MATCHED BY TARGET THEN
    INSERT (EmployeeID_NK, LastName, FirstName, Title, TitleOfCourtesy, BirthDate, HireDate,
            Address, City, Region, PostalCode, Country, HomePhone, Extension, Notes,
            ReportsTo_NK, PhotoPath, SOR_SK, staging_raw_id_nk)
    VALUES (src.EmployeeID, src.LastName, src.FirstName, src.Title, src.TitleOfCourtesy, src.BirthDate,
            src.HireDate, src.Address, src.City, src.Region, src.PostalCode, src.Country, src.HomePhone,
            src.Extension, src.Notes, src.ReportsTo, src.PhotoPath, @sor_sk, src.staging_raw_id_sk)
WHEN NOT MATCHED BY SOURCE
     AND tgt.IsDeleted = 0
     AND NOT EXISTS (
        SELECT 1 FROM [{database_name}].[{schema_name}].[{staging_table}] AS raw
        WHERE raw.EmployeeID = tgt.EmployeeID_NK
     ) THEN
    UPDATE SET tgt.IsDeleted   = 1,
               tgt.DeletedDate = SYSDATETIME()
OUTPUT $action, deleted.IsDeleted, inserted.IsDeleted INTO @changes;

-- Step 2: resolve the manager's surrogate key (only rows where it is missing or wrong)
UPDATE emp
SET    emp.ReportsTo_SK = mgr.EmployeeID_SK
FROM   [{database_name}].[{schema_name}].[{table_name}] AS emp
LEFT JOIN [{database_name}].[{schema_name}].[{table_name}] AS mgr
       ON mgr.EmployeeID_NK = emp.ReportsTo_NK
WHERE  EXISTS (SELECT emp.ReportsTo_SK EXCEPT SELECT mgr.EmployeeID_SK);

SELECT
    @rows_read                                                    AS rows_read,
    COUNT(CASE WHEN merge_action = 'INSERT' THEN 1 END)           AS rows_inserted,
    COUNT(CASE WHEN merge_action = 'UPDATE'
                AND NOT (was_deleted = 0 AND is_deleted = 1) THEN 1 END) AS rows_updated,
    COUNT(CASE WHEN merge_action = 'UPDATE'
                AND was_deleted = 0 AND is_deleted = 1 THEN 1 END)        AS rows_deleted
FROM @changes;