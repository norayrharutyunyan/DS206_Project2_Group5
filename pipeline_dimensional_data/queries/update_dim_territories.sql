/*  update_dim_territories.sql  -  DimTerritories, SCD4 (current table + full history table)
    Step 1: MERGE staging into the current table (overwrite, stable _SK); RegionID_SK looked up in DimRegion
    Step 2: close open history rows that no longer match the current table
    Step 3: open a history row for every territory without an open one (first version starts 1900-01-01)
    Identifiers: {database_name}, {schema_name}, {table_name}, {history_table}, {staging_table}
    Values (?):  execution_id
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @now DATETIME2(0) = SYSDATETIME();
DECLARE @sor_sk INT = (SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
                       WHERE staging_raw_table_name = N'{staging_table}');
DECLARE @rows_read INT = (SELECT COUNT(*) FROM [{database_name}].[{schema_name}].[{staging_table}]);
DECLARE @changes TABLE (merge_action NVARCHAR(10));

-- Step 1: current table
MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING (
    SELECT s.staging_raw_id_sk, s.TerritoryID, s.TerritoryDescription, s.TerritoryCode,
           s.RegionID AS RegionID_NK, r.RegionID_SK
    FROM [{database_name}].[{schema_name}].[{staging_table}] AS s
    LEFT JOIN [{database_name}].[{schema_name}].[DimRegion] AS r ON r.RegionID_NK = s.RegionID
    WHERE NOT EXISTS (
        SELECT 1
        FROM [{database_name}].[audit].[validation_errors] AS ve
        WHERE ve.execution_id   = @execution_id
          AND ve.staging_table  = N'{staging_table}'
          AND ve.staging_raw_id = s.staging_raw_id_sk
    )
) AS src
ON tgt.TerritoryID_NK = src.TerritoryID
WHEN MATCHED AND EXISTS (
        SELECT tgt.TerritoryDescription, tgt.TerritoryCode, tgt.RegionID_NK, tgt.RegionID_SK
        EXCEPT
        SELECT src.TerritoryDescription, src.TerritoryCode, src.RegionID_NK, src.RegionID_SK
    ) THEN
    UPDATE SET tgt.TerritoryDescription = src.TerritoryDescription,
               tgt.TerritoryCode        = src.TerritoryCode,
               tgt.RegionID_NK          = src.RegionID_NK,
               tgt.RegionID_SK          = src.RegionID_SK,
               tgt.LastUpdated          = @now,
               tgt.SOR_SK               = @sor_sk,
               tgt.staging_raw_id_nk    = src.staging_raw_id_sk
WHEN NOT MATCHED BY TARGET THEN
    INSERT (TerritoryID_NK, TerritoryDescription, TerritoryCode, RegionID_NK, RegionID_SK,
            LastUpdated, SOR_SK, staging_raw_id_nk)
    VALUES (src.TerritoryID, src.TerritoryDescription, src.TerritoryCode, src.RegionID_NK, src.RegionID_SK,
            @now, @sor_sk, src.staging_raw_id_sk)
OUTPUT $action INTO @changes;

-- Step 2: close history rows that differ from the current table
UPDATE h
SET    h.ValidTo = @now
FROM   [{database_name}].[{schema_name}].[{history_table}] AS h
JOIN   [{database_name}].[{schema_name}].[{table_name}]   AS c ON c.TerritoryID_SK = h.TerritoryID_SK
WHERE  h.ValidTo IS NULL
  AND  EXISTS (
        SELECT h.TerritoryDescription, h.TerritoryCode, h.RegionID_NK, h.RegionID_SK
        EXCEPT
        SELECT c.TerritoryDescription, c.TerritoryCode, c.RegionID_NK, c.RegionID_SK
       );

-- Step 3: open a history row for every territory that has none open
INSERT INTO [{database_name}].[{schema_name}].[{history_table}]
       (TerritoryID_SK, TerritoryID_NK, TerritoryDescription, TerritoryCode, RegionID_SK, RegionID_NK,
        ValidFrom, ValidTo, SOR_SK, staging_raw_id_nk)
SELECT c.TerritoryID_SK, c.TerritoryID_NK, c.TerritoryDescription, c.TerritoryCode, c.RegionID_SK, c.RegionID_NK,
       CASE WHEN EXISTS (SELECT 1 FROM [{database_name}].[{schema_name}].[{history_table}] AS old
                         WHERE old.TerritoryID_SK = c.TerritoryID_SK)
            THEN @now
            ELSE CAST('1900-01-01' AS DATETIME2(0)) END,
       NULL, c.SOR_SK, c.staging_raw_id_nk
FROM   [{database_name}].[{schema_name}].[{table_name}] AS c
WHERE  NOT EXISTS (
        SELECT 1 FROM [{database_name}].[{schema_name}].[{history_table}] AS h
        WHERE h.TerritoryID_SK = c.TerritoryID_SK AND h.ValidTo IS NULL
       );

SELECT
    @rows_read                                          AS rows_read,
    COUNT(CASE WHEN merge_action = 'INSERT' THEN 1 END) AS rows_inserted,
    COUNT(CASE WHEN merge_action = 'UPDATE' THEN 1 END) AS rows_updated,
    COUNT(CASE WHEN merge_action = 'DELETE' THEN 1 END) AS rows_deleted
FROM @changes;