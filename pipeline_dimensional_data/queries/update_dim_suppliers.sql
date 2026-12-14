/*  update_dim_suppliers.sql  -  DimSuppliers, SCD3 with (soft) delete
    SCD3 attribute: ContactName (current + prior + date of last change); all other columns SCD1.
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
    SELECT s.staging_raw_id_sk, s.SupplierID, s.CompanyName, s.ContactName, s.ContactTitle,
           s.Address, s.City, s.Region, s.PostalCode, s.Country, s.Phone, s.Fax, s.HomePage
    FROM [{database_name}].[{schema_name}].[{staging_table}] AS s
    WHERE NOT EXISTS (
        SELECT 1
        FROM [{database_name}].[audit].[validation_errors] AS ve
        WHERE ve.execution_id   = @execution_id
          AND ve.staging_table  = N'{staging_table}'
          AND ve.staging_raw_id = s.staging_raw_id_sk
    )
) AS src
ON tgt.SupplierID_NK = src.SupplierID
WHEN MATCHED AND EXISTS (
        SELECT tgt.CompanyName, tgt.ContactName_Current, tgt.ContactTitle, tgt.Address, tgt.City,
               tgt.Region, tgt.PostalCode, tgt.Country, tgt.Phone, tgt.Fax, tgt.HomePage, tgt.IsDeleted
        EXCEPT
        SELECT src.CompanyName, src.ContactName, src.ContactTitle, src.Address, src.City,
               src.Region, src.PostalCode, src.Country, src.Phone, src.Fax, src.HomePage, CAST(0 AS BIT)
    ) THEN
    UPDATE SET
        -- SCD3 part: shift current -> prior only when the contact itself changed
        tgt.ContactName_Prior     = CASE WHEN tgt.ContactName_Current IS DISTINCT FROM src.ContactName
                                         THEN tgt.ContactName_Current ELSE tgt.ContactName_Prior END,
        tgt.ContactName_ChangedOn = CASE WHEN tgt.ContactName_Current IS DISTINCT FROM src.ContactName
                                         THEN SYSDATETIME() ELSE tgt.ContactName_ChangedOn END,
        tgt.ContactName_Current   = src.ContactName,
        -- SCD1 part: overwrite everything else
        tgt.CompanyName           = src.CompanyName,
        tgt.ContactTitle          = src.ContactTitle,
        tgt.Address               = src.Address,
        tgt.City                  = src.City,
        tgt.Region                = src.Region,
        tgt.PostalCode            = src.PostalCode,
        tgt.Country               = src.Country,
        tgt.Phone                 = src.Phone,
        tgt.Fax                   = src.Fax,
        tgt.HomePage              = src.HomePage,
        tgt.IsDeleted             = 0,
        tgt.DeletedDate           = NULL,
        tgt.SOR_SK                = @sor_sk,
        tgt.staging_raw_id_nk     = src.staging_raw_id_sk
WHEN NOT MATCHED BY TARGET THEN
    INSERT (SupplierID_NK, CompanyName, ContactName_Current, ContactTitle, Address, City, Region,
            PostalCode, Country, Phone, Fax, HomePage, SOR_SK, staging_raw_id_nk)
    VALUES (src.SupplierID, src.CompanyName, src.ContactName, src.ContactTitle, src.Address, src.City,
            src.Region, src.PostalCode, src.Country, src.Phone, src.Fax, src.HomePage,
            @sor_sk, src.staging_raw_id_sk)
WHEN NOT MATCHED BY SOURCE
     AND tgt.IsDeleted = 0
     AND NOT EXISTS (
        SELECT 1 FROM [{database_name}].[{schema_name}].[{staging_table}] AS raw
        WHERE raw.SupplierID = tgt.SupplierID_NK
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