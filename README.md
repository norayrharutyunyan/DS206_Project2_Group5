# DS206 Project 2 – Group 5

Dimensional Data Store (`ORDER_DDS`) built on SQL Server (Docker) with a Python ETL pipeline,
Pydantic data-quality validation, audit logging and a pytest suite.

> Work in progress – sections below will be completed as the project is built.

## Repository structure
```
DS206_Project2_Group5/
├── README.md
├── main.py                     # CLI entrypoint (TODO)
├── utils.py                    # flow-agnostic helpers (TODO)
├── logger.py                   # structured logger (TODO)
├── sql_server_config.cfg       # DB connection settings (TODO)
├── requirements.txt            # pinned dependencies (TODO)
├── docker/
│   ├── docker-compose.yml
│   └── init_db.sh
├── infrastructure_initiation/
│   ├── dimensional_db_creation.sql
│   ├── staging_raw_table_creation.sql
│   └── dimensional_db_table_creation.sql
├── pipeline_dimensional_data/  # flow.py, tasks.py, config.py, validators.py, queries/ (TODO)
├── logs/
├── dashboard/
└── tests/
```

## Docker setup (SQL Server)
Requires Docker Desktop.

```bash
cd docker
docker compose up -d
docker compose ps          # wait until STATUS shows "healthy"
```

On startup, `init_db.sh` starts SQL Server, waits for it, and runs the three DDL scripts in
`infrastructure_initiation/` in order, so `ORDER_DDS` is ready as soon as the container is healthy.

| Setting | Default | Override |
|---|---|---|
| Host / port | `localhost,1433` | `MSSQL_PORT` |
| User | `sa` | – |
| Password | `DS206_Group5!Pass` | `MSSQL_SA_PASSWORD` (env var or `docker/.env`) |

Stop with `docker compose down`. Use `docker compose down -v` to delete the database volume and start from scratch.

## Infrastructure initiation
Docker runs these automatically. To run them by hand, use this order:

1. `dimensional_db_creation.sql` – creates the empty `ORDER_DDS` database.
2. `staging_raw_table_creation.sql` – one `staging_raw_<Table>` per source table, each with a
   `staging_raw_id_sk` IDENTITY primary key.
3. `dimensional_db_table_creation.sql` – sequences, `Dim_SOR`, dimensions, `FactOrders`,
   `fact_error`, and the `audit` schema (`audit.pipeline_runs`, `audit.task_logs`).

All scripts are safe to re-run (objects are only created if missing).
If you run them with `sqlcmd`, pass `-I` (QUOTED_IDENTIFIER ON).

### Group 5 dimensional model
| Table | Type | Notes |
|---|---|---|
| DimCategories | SCD1 | overwrite in place |
| DimCustomers | SCD2 | `ValidFrom`, `ValidTo`, `IsCurrent`; durable key `CustomerID_DK` |
| DimEmployees | SCD1 with delete | soft delete: `IsDeleted`, `DeletedDate` |
| DimProducts | SCD2 | `ValidFrom`, `ValidTo`, `IsCurrent`; durable key `ProductID_DK` |
| DimRegion | SCD4 | current table + `DimRegion_History` |
| DimShippers | SCD1 with delete | soft delete: `IsDeleted`, `DeletedDate` |
| DimSuppliers | SCD3 with delete | `ContactName_Current` / `ContactName_Prior` + soft delete. ContactName was chosen because supplier contacts change most often and "who was our previous contact?" is a real business question |
| DimTerritories | SCD4 | current table + `DimTerritories_History` |
| FactOrders | Accumulating snapshot | grain = one order line (`OrderID_NK`, `ProductID_NK`); `_SK` = dimension version valid on the order date, `_DK` = entity (for "as of today" reporting) |
| fact_error | – | order lines rejected for missing / invalid keys |
| audit.validation_errors | – | one row per failed field from Pydantic validation (staging table + staging_raw_id + field + reason) |

## Setup, CLI usage, data-quality rules, audit schema, tests
_TODO_
