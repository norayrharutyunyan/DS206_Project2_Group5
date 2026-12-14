/*  update_dim_shippers.sql  -  DimShippers, SCD1 with (soft) delete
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

MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING (
    SELECT s.staging_raw_id_sk, s.ShipperID, s.CompanyName, s.Phone
    FROM [{database_name}].[{schema_name}].[{staging_table}] AS s
    WHERE NOT EXISTS (
        SELECT 1
        FROM [{database_name}].[audit].[validation_errors] AS ve
        WHERE ve.execution_id   = @execution_id
          AND ve.staging_table  = N'{staging_table}'
          AND ve.staging_raw_id = s.staging_raw_id_sk
    )
) AS src
ON tgt.ShipperID_NK = src.ShipperID
WHEN MATCHED AND EXISTS (
        SELECT tgt.CompanyName, tgt.Phone, tgt.IsDeleted
        EXCEPT
        SELECT src.CompanyName, src.Phone, CAST(0 AS BIT)
    ) THEN
    UPDATE SET tgt.CompanyName       = src.CompanyName,
               tgt.Phone             = src.Phone,
               tgt.IsDeleted         = 0,
               tgt.DeletedDate       = NULL,
               tgt.SOR_SK            = @sor_sk,
               tgt.staging_raw_id_nk = src.staging_raw_id_sk
WHEN NOT MATCHED BY TARGET THEN
    INSERT (ShipperID_NK, CompanyName, Phone, SOR_SK, staging_raw_id_nk)
    VALUES (src.ShipperID, src.CompanyName, src.Phone, @sor_sk, src.staging_raw_id_sk)
WHEN NOT MATCHED BY SOURCE
     AND tgt.IsDeleted = 0
     AND NOT EXISTS (
        SELECT 1 FROM [{database_name}].[{schema_name}].[{staging_table}] AS raw
        WHERE raw.ShipperID = tgt.ShipperID_NK
     ) THEN
    UPDATE SET tgt.IsDeleted   = 1,
               tgt.DeletedDate = SYSDATETIME()
OUTPUT $action, deleted.IsDeleted, inserted.IsDeleted INTO @changes;

SELECT
    @rows_read                                                    AS rows_read,
    COUNT(CASE WHEN merge_action = 'INSERT' THEN 1 END)           AS rows_inserted,
    COUNT(CASE WHEN merge_action = 'UPDATE'
                AND NOT (was_deleted = 0 AND is_deleted = 1) THEN 1 END) AS rows_updated,
    COUNT(CASE WHEN merge_action = 'UPDATE'
                AND was_deleted = 0 AND is_deleted = 1 THEN 1 END)        AS rows_deleted
FROM @changes;