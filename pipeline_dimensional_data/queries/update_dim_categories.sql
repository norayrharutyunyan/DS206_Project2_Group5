/*  update_dim_categories.sql  -  DimCategories, SCD1 (overwrite, no history)
    Identifiers: {database_name}, {schema_name}, {table_name}, {staging_table}
    Values (?):  execution_id
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @sor_sk INT = (SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
                       WHERE staging_raw_table_name = N'{staging_table}');
DECLARE @rows_read INT = (SELECT COUNT(*) FROM [{database_name}].[{schema_name}].[{staging_table}]);
DECLARE @changes TABLE (merge_action NVARCHAR(10));

MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING (
    SELECT s.staging_raw_id_sk, s.CategoryID, s.CategoryName, s.Description
    FROM [{database_name}].[{schema_name}].[{staging_table}] AS s
    WHERE NOT EXISTS (
        SELECT 1
        FROM [{database_name}].[audit].[validation_errors] AS ve
        WHERE ve.execution_id   = @execution_id
          AND ve.staging_table  = N'{staging_table}'
          AND ve.staging_raw_id = s.staging_raw_id_sk
    )
) AS src
ON tgt.CategoryID_NK = src.CategoryID
WHEN MATCHED AND EXISTS (
        SELECT tgt.CategoryName, tgt.Description
        EXCEPT
        SELECT src.CategoryName, src.Description
    ) THEN
    UPDATE SET tgt.CategoryName      = src.CategoryName,
               tgt.Description       = src.Description,
               tgt.SOR_SK            = @sor_sk,
               tgt.staging_raw_id_nk = src.staging_raw_id_sk
WHEN NOT MATCHED BY TARGET THEN
    INSERT (CategoryID_NK, CategoryName, Description, SOR_SK, staging_raw_id_nk)
    VALUES (src.CategoryID, src.CategoryName, src.Description, @sor_sk, src.staging_raw_id_sk)
OUTPUT $action INTO @changes;

SELECT
    @rows_read                                          AS rows_read,
    COUNT(CASE WHEN merge_action = 'INSERT' THEN 1 END) AS rows_inserted,
    COUNT(CASE WHEN merge_action = 'UPDATE' THEN 1 END) AS rows_updated,
    COUNT(CASE WHEN merge_action = 'DELETE' THEN 1 END) AS rows_deleted
FROM @changes;