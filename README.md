# DS206 Group Project 2 – Group 5: `ORDER_DDS` Dimensional Data Store

A reproducible data pipeline that loads the Northwind-style order data from `data/raw_data_source.xlsx`
into a dimensional data store (`ORDER_DDS`) on a Dockerized SQL Server. Each run:

1. refreshes the raw **staging** tables from the Excel file: order data **by date window** (`loaded_date`),
   reference data completely,
2. **validates** every staging row with strict Pydantic models (bad rows are quarantined, broken batches halt the run),
3. updates **8 dimensions** with the SCD type assigned to Group 5 (SCD1, SCD1 with delete, SCD2, SCD3, SCD4),
4. loads the **FactOrders** accumulating snapshot and routes rejected order lines to **fact_error**,
5. records everything in an **audit** schema and a structured **log file**, all tied together by one `execution_id`.

---

## Contents
1. [Team](#team)
2. [Repository structure](#repository-structure)
3. [Architecture overview](#architecture-overview)
4. [Setup](#setup)
5. [Running the pipeline](#running-the-pipeline)
6. [Dimensional model](#dimensional-model)
7. [Data quality rules](#data-quality-rules)
8. [Audit schema](#audit-schema)
9. [Logging](#logging)
10. [Testing](#testing)
11. [Design decisions and assumptions](#design-decisions-and-assumptions)
12. [Troubleshooting](#troubleshooting)

---

## Team
| Member | GitHub | Main contribution (PR) |
|---|---|---|
| Norayr Harutyunyan | @norayrharutyunyan | project setup, infrastructure, logger/utils, staging, validation, flow & CLI, README |
| Miqayel Harutyunyan | @mikayelharutyunyan14 | SCD1 / SCD1-with-delete / SCD3 dimension scripts |
| Tatev Beglaryan | @tatevbeglaryan | SCD4 / SCD2 dimension scripts, PowerBI Dashboard |
| Samvel Stepanyan | @sstepanyan09 | fact and fact_error scripts |
| Emilya Sepoyan | @aylime-s | pytest suite |


---

## Repository structure
```
DS206_Project2_Group5/
├── README.md
├── main.py                        # CLI entrypoint
├── utils.py                       # flow-agnostic helpers (UUIDs, .sql files, config, connections, script runner)
├── logger.py                      # structured logger (execution_id on every line)
├── sql_server_config.cfg          # DB connection settings (no password)
├── requirements.txt               # pinned dependencies
├── pytest.ini                     # pytest settings + "integration" marker
├── .env.example                   # template for the git-ignored .env (SQL Server password)
├── data/
│   └── raw_data_source.xlsx       # source data (10 sheets)
├── docker/
│   ├── docker-compose.yml         # SQL Server 2022 container
│   └── init_db.sh                 # starts SQL Server and runs the DDL scripts on every start
├── infrastructure_initiation/
│   ├── dimensional_db_creation.sql        # CREATE DATABASE ORDER_DDS
│   ├── staging_raw_table_creation.sql     # 10 staging_raw_* tables
│   └── dimensional_db_table_creation.sql  # sequences, Dim_SOR, dimensions, history tables,
│                                          # FactOrders, fact_error, audit schema
├── pipeline_dimensional_data/
│   ├── config.py                  # flow configuration: source file, staging mapping, task order
│   ├── validators.py              # Pydantic staging models + duplicate-key check
│   ├── tasks.py                   # staging load, validation, SQL tasks, audit helpers
│   ├── flow.py                    # DimensionalDataFlow orchestration class
│   └── queries/                   # parametrized T-SQL scripts
│       ├── update_dim_categories.sql   update_dim_customers.sql   update_dim_employees.sql
│       ├── update_dim_products.sql     update_dim_region.sql      update_dim_shippers.sql
│       ├── update_dim_suppliers.sql    update_dim_territories.sql
│       ├── update_fact.sql
│       └── update_fact_error.sql
├── logs/
│   └── logs_dimensional_data_pipeline.txt
├── dashboard/                     # Power BI dashboard (extra credit)
└── tests/
    ├── conftest.py                # shared fixtures (fake connection/cursor/logger, sample rows)
    ├── test_utils.py  test_validators.py  test_tasks.py  test_flow.py
    └── test_integration.py        # end-to-end tests against the Docker database
```

---

## Architecture overview
```
data/raw_data_source.xlsx
        │  1. load_staging  (ONE transaction)
        │       Orders, OrderDetails: DELETE WHERE loaded_date BETWEEN start_date AND end_date, re-insert that window
        │       8 reference tables:   TRUNCATE + full reload
        ▼
dbo.staging_raw_*  ── every row gets a staging_raw_id_sk (IDENTITY) and a loaded_date
        │  2. validate_staging    (Pydantic, strict; this run's rows) ──► audit.validation_errors
        ▼                           invalid rows stay in staging (quarantined);
                                    halt if a reference table is empty or > 10% of a table's rows are invalid
dimensions (quarantined rows skipped), in dependency order:
  3. DimCategories   SCD1
  4. DimSuppliers    SCD3 with delete
  5. DimRegion       SCD4  (+ DimRegion_History)
  6. DimTerritories  SCD4  (+ DimTerritories_History)   needs DimRegion
  7. DimProducts     SCD2                               needs DimSuppliers, DimCategories
  8. DimShippers     SCD1 with delete
  9. DimEmployees    SCD1 with delete  (+ ReportsTo_SK resolved inside the dimension)
 10. DimCustomers    SCD2
        ▼
 11. FactOrders  (MERGE; accumulating snapshot; staging slices with loaded_date in start_date..end_date)
 12. fact_error  (valid lines whose order or dimension keys were not found, with a reason)

Every step: a row in audit.task_logs (RUNNING → SUCCESS / FAILED / SKIPPED), log lines with the run's execution_id.
Whole run:  a row in audit.pipeline_runs (RUNNING → SUCCESS / FAILED).
```

**How the Python code is organised**

| Layer | File | Responsibility |
|---|---|---|
| Entry point | `main.py` | parses `--start_date` / `--end_date`, runs the flow, sets the exit code |
| Orchestration | `pipeline_dimensional_data/flow.py` | `DimensionalDataFlow`: creates `execution_id`, registers the run, runs every task through the audit wrapper in order, stops at the first failure and marks the remaining tasks `SKIPPED` |
| Tasks | `pipeline_dimensional_data/tasks.py` | each task returns `{'success': True/False}` plus row counts; transactions are rolled back on failure |
| Configuration | `pipeline_dimensional_data/config.py` | source file, staging mapping, **task order**, placeholders per script |
| Validation | `pipeline_dimensional_data/validators.py` | one strict Pydantic model per staging table |
| Helpers | `utils.py`, `logger.py` | config/password/connection, `.sql` reading and execution, UUIDs, logging |
| SQL | `pipeline_dimensional_data/queries/*.sql` | the actual SCD / fact logic, parametrized |

**How the SQL scripts are parametrized**

- **Names** (database, schema, tables, sequences) are `{placeholders}` filled by Python with `str.format`:
  `{database_name}`, `{schema_name}`, `{table_name}`, `{staging_table}`, and where needed `{history_table}`, `{dk_sequence}`.
- **Values** are `?` parameters sent separately by pyodbc, declared once at the top of each script:
  `DECLARE @execution_id UNIQUEIDENTIFIER = ?;` (all scripts) and `@start_date`, `@end_date` (fact scripts).
- The fact scripts read only the staging slices of the run: `WHERE loaded_date BETWEEN @start_date AND @end_date`.
- Every script starts with `SET NOCOUNT ON; SET XACT_ABORT ON;`, never commits itself (Python owns the
  transaction) and ends with one `SELECT` of `rows_read, rows_inserted, rows_updated, rows_deleted`.

---

## Setup

### Prerequisites
- **Docker Desktop** (on Apple Silicon: *Settings → General → Use Rosetta for x86_64/amd64 emulation*; the SQL Server image is amd64 only).
- **Python 3.10+** (developed and tested with Python 3.14).
- **Microsoft ODBC Driver 18 for SQL Server** (needed by `pyodbc`):
  - macOS (Homebrew):
    ```bash
    brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release
    brew trust --formula microsoft/mssql-release/msodbcsql18     # recent Homebrew versions require this
    HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18
    ```
  - Windows: install "ODBC Driver 18 for SQL Server" from Microsoft's download page.

### 1. Clone and create your `.env`
```bash
git clone https://github.com/norayrharutyunyan/DS206_Project2_Group5.git
cd DS206_Project2_Group5
cp .env.example .env
```
Edit `.env` and set **your own** password (it is git-ignored and never committed):
```
MSSQL_SA_PASSWORD=YourOwnPassword_2026
```
Rules (SQL Server rejects weak passwords): 8+ characters with uppercase, lowercase and digits; for symbols use only
`_` or `-`; no `$`, `#`, quotes or spaces. Optionally set `MSSQL_PORT` if port 1433 is taken.

### 2. Start SQL Server (Docker)
All commands run from `docker/` and **all need `--env-file ../.env`** (Compose only auto-loads a `.env` from its own folder):
```bash
cd docker
docker compose --env-file ../.env up -d        # start; first start downloads ~1.5 GB
docker compose --env-file ../.env ps           # wait for STATUS "healthy"
docker compose --env-file ../.env logs sqlserver | grep init_db
cd ..
```
On every start, `init_db.sh` starts SQL Server, waits for it, then runs the three scripts in
`infrastructure_initiation/` in order (`sqlcmd -I`). The container becomes **healthy** only after they finish
(`[init_db] ORDER_DDS initialisation complete.`).

- The scripts are **idempotent** (`IF OBJECT_ID(...) IS NULL` guards), so a restart is safe.
- **New** tables/objects: `docker compose --env-file ../.env restart` is enough.
- **Changed** tables (new columns): existing tables are skipped by the guards, so recreate the database with
  `docker compose --env-file ../.env down -v` and `up -d` (this deletes all data).
- The port is bound to `127.0.0.1` only, so the database is not reachable from other machines on your network.

Connect with SSMS / Azure Data Studio / DBeaver: server `127.0.0.1,1433`, user `sa`, your `.env` password.

### 3. Python environment
```bash
python3 -m venv .venv
source .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 4. Connection configuration
`sql_server_config.cfg` holds everything except the password:
```ini
[ORDER_DDS]
driver = ODBC Driver 18 for SQL Server
server = 127.0.0.1,1433
database = ORDER_DDS
username = sa
trust_server_certificate = yes
```
`utils.get_connection()` combines it with `MSSQL_SA_PASSWORD` from `.env` (or from the real environment, which
takes precedence). Connections are opened with **autocommit off**: tasks commit or roll back explicitly.

---

## Running the pipeline
```bash
python main.py --start_date=YYYY-MM-DD --end_date=YYYY-MM-DD
```
| Argument | Meaning |
|---|---|
| `--start_date` | first day of the fact load window (inclusive) |
| `--end_date` | last day of the fact load window (inclusive) |

**Examples**
```bash
# full load (the source contains orders from 1996-07-04 to 1998-05-06)
python main.py --start_date=1996-07-01 --end_date=1998-05-31

# one month: reload and process only the orders of March 1997
python main.py --start_date=1997-03-01 --end_date=1997-03-31
```
The run prints `execution_id=<uuid> success=True|False` and exits with code **0** on success, **1** on failure.
Invalid arguments (not `YYYY-MM-DD`, start after end, missing argument) are rejected before anything runs.

**What the window controls: `loaded_date`.** Every staging row has a `loaded_date`, the load slice it belongs to.

| Staging tables | `loaded_date` | Refresh on each run |
|---|---|---|
| `staging_raw_Orders`, `staging_raw_OrderDetails` (transactional) | the order date (an order line takes its order's date) | **by window:** `DELETE … WHERE loaded_date BETWEEN start_date AND end_date`, then insert the source orders of that window. Rows of other periods stay in staging |
| the 8 reference tables | the date of the run | **complete:** `TRUNCATE` + full reload |

The reference tables are always loaded completely because the dimensions need the **whole** source to detect
changes and deletes (a partial customer list would soft-delete everyone outside the window). `TRUNCATE` cannot
filter rows, so the windowed tables use `DELETE … WHERE`. Validation checks this run's rows (the window for the
transactional tables), and the fact scripts read only the staging slices with `loaded_date` in the window.

- **Targeted re-runs / backfills:** re-running a window replaces exactly that period; other periods are untouched.
- **Accumulating snapshot:** when an order changes later (e.g. its `ShippedDate` is filled in), re-running the
  window of its order date reloads it, and the `MERGE` updates the existing fact rows in place.
- A window without orders (e.g. 2001) is valid: it simply loads no order data.
- `DELETE` does not reset IDENTITY, so `staging_raw_id_sk` of the two transactional tables keeps growing
  across loads (still unique).

**Re-runs are idempotent**: running the same command twice changes nothing the second time
(every dimension and fact task reports 0 inserted / 0 updated).

**Pipeline steps** (as recorded in `audit.task_logs.task_name`)

| # | task_name | source | target |
|---|---|---|---|
| 1 | `load_staging` | `raw_data_source.xlsx` | `staging_raw_*` (orders by window, reference data fully) |
| 2 | `validate_staging` | `staging_raw_*` | `audit.validation_errors` |
| 3–10 | `update_dim_categories`, `_suppliers`, `_region`, `_territories`, `_products`, `_shippers`, `_employees`, `_customers` | `staging_raw_<X>` | `Dim<X>` |
| 11 | `update_fact` | `staging_raw_OrderDetails` + `staging_raw_Orders` + dimensions | `FactOrders` |
| 12 | `update_fact_error` | same | `fact_error` |

A task runs only if every task before it succeeded. If one fails, the rest are recorded as `SKIPPED` and
the run as `FAILED` (e.g. *"Task 'update_dim_products' failed; 5 downstream task(s) skipped"*).

---

## Dimensional model

### Key conventions
| Column | Meaning |
|---|---|
| `<Entity>ID_SK` | surrogate key (from a `SEQUENCE` per dimension); one per row/version |
| `<Entity>ID_NK` | natural key from the source system |
| `<Entity>ID_DK` | durable key (SCD2 dimensions only): the same for every version of one entity |
| `SOR_SK` | FK to `Dim_SOR`: which staging table the row came from |
| `staging_raw_id_nk` / `staging_raw_id_sk` / `staging_raw_id` | the row id in that staging table (lineage) |

`Dim_SOR` lists the 10 staging tables (seeded by the DDL). **SEQUENCE vs IDENTITY**: we use a SEQUENCE for
dimension surrogate and durable keys, because other tables reference them and a durable key must be reused across
SCD2 versions, which IDENTITY cannot do; IDENTITY is used for append-only tables (staging, fact, history, audit)
where a key only numbers rows.

### Group 5 tables
| Table | Type | Behaviour |
|---|---|---|
| `DimCategories` | SCD1 | changed values are overwritten; same `_SK` |
| `DimCustomers` | SCD2 + durable key | **tracked** (new version): Address, City, Region, PostalCode, Country; **type 1** (overwrite current version): CompanyName, ContactName, ContactTitle, Phone, Fax. `ValidFrom`/`ValidTo`/`IsCurrent`; first version valid from 1900-01-01 |
| `DimEmployees` | SCD1 with delete | soft delete (`IsDeleted`, `DeletedDate`); `ReportsTo_SK` resolved from `ReportsTo_NK` inside the dimension; Excel line-break artefacts (`_x000D_`) removed from `Address` |
| `DimProducts` | SCD2 + durable key | **tracked**: UnitPrice, supplier, category, Discontinued; **type 1**: ProductName, QuantityPerUnit, UnitsInStock, UnitsOnOrder, ReorderLevel. Supplier/category `_SK` looked up in their dimensions |
| `DimRegion` | SCD4 | current table + `DimRegion_History` (every version incl. the current one; `ValidTo` NULL = current) |
| `DimShippers` | SCD1 with delete | soft delete |
| `DimSuppliers` | SCD3 with delete | `ContactName_Current` / `ContactName_Prior` / `ContactName_ChangedOn`; other columns SCD1; soft delete. ContactName was chosen because supplier contacts change most often and "who was our previous contact?" is a real business question |
| `DimTerritories` | SCD4 | current table + `DimTerritories_History`; a move to another region is a new version |
| `FactOrders` | accumulating snapshot | grain = one order line (`OrderID_NK`, `ProductID_NK`); loaded with `MERGE` (insert new lines, update changed ones, e.g. a later `ShippedDate`); `SnapshotDate` = last change |
| `fact_error` | – | order lines that could not enter `FactOrders`, with `error_reason` |
| `audit.validation_errors` | – | one row per failed field from Pydantic validation |

**Soft delete**: a row missing from the source gets `IsDeleted = 1` (counted as `rows_deleted`); if it reappears it
is revived. A row that is merely *quarantined* in a run is **not** treated as deleted.

**Fact keys**: `CustomerID_SK` / `ProductID_SK` point to the dimension version **valid on the order date**
(`ValidFrom <= OrderDate < ValidTo`); `CustomerID_DK` / `ProductID_DK` allow "as of today" reporting by joining to
the current version. Employee, shipper and territory are matched by natural key (soft-deleted rows still match, so
historical orders keep their references).

**Note for reporting**: `Freight` is an order-level amount repeated on every line of the order; do not sum it across
lines without de-duplicating by `OrderID_NK`.

---

## Data quality rules
Validation runs right after the staging load, on **this run's rows in the staging tables** (the window for
Orders/OrderDetails, everything for the reference tables), in Pydantic **strict mode** (no type coercion: e.g.
the string `"5"` is not accepted as an integer). Text is stripped of padding before checks.

| Table | Rules |
|---|---|
| all | primary key required; integer IDs > 0; key unique within the table (duplicates: **every copy** is quarantined) |
| Categories | `CategoryName` not empty |
| Customers | `CustomerID` exactly 5 characters; `CompanyName` not empty |
| Employees | `LastName`, `FirstName` not empty; `BirthDate` before `HireDate`; `HireDate` not in the future; `ReportsTo` > 0 if present |
| OrderDetails | `OrderID`, `ProductID` required (unique as a pair); `UnitPrice` > 0; `Quantity` > 0; `Discount` in [0, 1] |
| Orders | `CustomerID` (5 chars), `EmployeeID`, `OrderDate`, `ShipVia`, `TerritoryID` required; `RequiredDate` and `ShippedDate` not before `OrderDate`; `Freight` ≥ 0 |
| Products | `ProductName` not empty; `SupplierID`, `CategoryID` required; `UnitPrice`, stock, on-order and reorder counts ≥ 0; `Discontinued` required |
| Region / Shippers / Suppliers | description / company name not empty |
| Territories | `TerritoryID` (string, keeps leading zeros) and `TerritoryDescription` not empty; `RegionID` required |

**Severity**
Rejected rows end up in exactly **one** place, depending on which quality gate rejects them:

| Gate | Catches | Rejected rows |
|---|---|---|
| 1. Validation (Pydantic) | technical problems: types, missing values, ranges, duplicate keys | **stay in staging** (quarantined) and are recorded in `audit.validation_errors` |
| 2. Loading (dimensions, fact) | valid order lines whose order or dimension keys are not found | `fact_error` |

- **Quarantine** (row level): one row per failed field in `audit.validation_errors` (staging table, staging row id,
  field, message). The row stays in staging; dimension and fact scripts skip it for that run. It is **not** copied
  to `fact_error`.
- **Halt** (batch level): the run stops after validation if a **reference** staging table is **empty** (an empty
  source would otherwise soft-delete a whole "with delete" dimension) or if **more than 10 %** of a table's rows are
  invalid (`MAX_INVALID_SHARE` in `config.py`). An empty window for the order tables is allowed. The errors are
  still saved so the cause can be inspected.

**fact_error reasons** (combined with `; `): `order not found`, `customer / employee / product / shipper / territory
not found`. On a re-run, the window's error rows are deleted and re-inserted, so `fact_error` always shows the
*current* problems.

---

## Audit schema
```
audit.pipeline_runs      one row per run
  execution_id (UUID, PK) | start_date_param | end_date_param | started_at | ended_at
  status (RUNNING / SUCCESS / FAILED) | error_message

audit.task_logs          one row per task per run
  task_log_id (IDENTITY, PK) | execution_id (FK) | task_name | source_table | target_table
  started_at | ended_at | rows_read | rows_inserted | rows_updated | rows_deleted | rows_quarantined
  status (RUNNING / SUCCESS / FAILED / SKIPPED)

audit.validation_errors  one row per failed field
  validation_error_id (IDENTITY, PK) | execution_id (FK) | staging_table | staging_raw_id
  field_name (NULL for row-level checks, e.g. duplicates) | error_message | logged_at
```
A task's audit row is committed **before** the task starts, so it survives a rollback (it is then closed as
`FAILED`). For SQL tasks, the task's changes and its final audit update are committed **together**.

**Useful queries**
```sql
-- latest runs
SELECT TOP 10 execution_id, start_date_param, end_date_param, started_at, ended_at, status, error_message
FROM audit.pipeline_runs ORDER BY started_at DESC;

-- what each task of the latest run did
SELECT t.task_name, t.status, t.rows_read, t.rows_inserted, t.rows_updated, t.rows_deleted, t.rows_quarantined,
       DATEDIFF(MILLISECOND, t.started_at, t.ended_at) AS duration_ms
FROM audit.task_logs AS t
WHERE t.execution_id = (SELECT TOP 1 execution_id FROM audit.pipeline_runs ORDER BY started_at DESC)
ORDER BY t.task_log_id;

-- validation failures of the latest run
SELECT staging_table, staging_raw_id, field_name, error_message
FROM audit.validation_errors
WHERE execution_id = (SELECT TOP 1 execution_id FROM audit.pipeline_runs ORDER BY started_at DESC);

-- current rejected order lines
SELECT OrderID_NK, ProductID_NK, error_reason, error_logged_at FROM dbo.fact_error ORDER BY OrderID_NK;
```

---

## Logging
`logs/logs_dimensional_data_pipeline.txt` (appended; also printed to the terminal). Every line carries the run's
`execution_id`, so the log lines of a run can be found from its row in `audit.pipeline_runs`:
```
2026-12-14 22:00:06 | INFO     | 33fe8d64-89a9-40b8-a447-e03940cc8f7e | exec | Run started: start_date=1996-07-01, end_date=1998-05-31
2026-12-14 22:00:08 | INFO     | 33fe8d64-89a9-40b8-a447-e03940cc8f7e | task_run_sql_script | update_fact: {'rows_read': 2155, 'rows_inserted': 2155, 'rows_updated': 0, 'rows_deleted': 0}
```
Format: `timestamp | level | execution_id | function | message`.

---

## Testing
```bash
pytest -m "not integration" -q     # unit tests: no database needed (104 tests)
pytest -m integration -v           # end-to-end tests against the Docker database (13 tests)
pytest -q                          # everything
```
| File | What it checks |
|---|---|
| `test_utils.py` | UUIDs, `.sql` reading (`FileNotFoundError`), config parsing (missing file/section, empty or incomplete config), missing password, connection string, `pyodbc.Error` propagation, script execution incl. errors in later statements; file system and `pyodbc` are mocked |
| `test_validators.py` | valid records accepted; wrong types (strict mode), missing keys and out-of-range values rejected; date rules; duplicate detection |
| `test_tasks.py` | window selection and `loaded_date`, `DELETE … WHERE loaded_date` for windowed tables vs `TRUNCATE` for reference tables, staging rollback, validation by window, quarantine and halting, audit helpers, SQL task rollback on `pyodbc.Error`, every configured task has a `.sql` file |
| `test_flow.py` | `DimensionalDataFlow.exec()` runs tasks in order; a task returning `{'success': False}` skips every downstream task (staging, validation, a dimension, the fact); the date window reaches staging, validation and the fact tasks but not the dimension tasks; CLI arguments and exit codes |
| `test_integration.py` | full load with audit rows, idempotent re-run, SCD1 / SCD1-with-delete / SCD2 / SCD3 / SCD4 transitions, `fact_error` routing, invalid rows staying in staging, halt on an empty reference table, `loaded_date` values, a one-month reload that leaves other months untouched, an empty window |

> ⚠️ **The integration tests delete all data in `ORDER_DDS`** before each test (so they can assert exact counts).
> Run `python main.py --start_date=1996-07-01 --end_date=1998-05-31` afterwards to rebuild the real data.
> They are skipped automatically when the database is not reachable.

The integration tests change the source without editing the Excel file: they replace `read_source_workbook` with an
edited copy of the data (e.g. a customer moving city) and then run the real `DimensionalDataFlow`.

---

## Design decisions and assumptions
| Topic | Decision |
|---|---|
| Staging refresh | `loaded_date` on every staging row; Orders/OrderDetails deleted and reloaded **by window** (`DELETE … WHERE loaded_date BETWEEN …`), reference tables fully reloaded (`TRUNCATE`); all 10 in one transaction |
| Staging constraints | none (all columns nullable, no FKs) so that bad rows can be caught and reported instead of failing the load |
| Secrets | password only in the git-ignored `.env`; Compose refuses to start without it (`${VAR:?...}`) |
| "With delete" | soft delete, so facts never lose their dimension row |
| SCD2 | only selected columns create a new version; first version valid from 1900-01-01 so old orders find a version |
| Durable keys | `_DK` on SCD2 dimensions and on the fact, for "as of today" reporting |
| SCD3 attribute | `ContactName` (current + prior + change date) |
| SCD4 | history table contains every version including the current one |
| Snapshot fact | interpreted as an **accumulating snapshot** (one row per order line, updated in place via MERGE) |
| Load window | staging slices with `loaded_date` (= order date) in `[start_date, end_date]`; later changes to an order are picked up by re-running its window |
| fact_error | valid lines with missing order or dimension keys only; invalid rows stay in staging (`audit.validation_errors`); delete-and-reinsert per window |
| Halting | empty reference staging table or > 10 % invalid rows (an empty order window is allowed) |

---

## Troubleshooting
| Symptom | Cause / fix |
|---|---|
| `required variable MSSQL_SA_PASSWORD is missing a value` | run Compose with `--env-file ../.env` from `docker/` |
| `Login timeout expired (HYT00)` | container not running/healthy (`docker compose --env-file ../.env ps`), or use `127.0.0.1` instead of `localhost` in `sql_server_config.cfg` |
| `failed to connect to the docker API` | start Docker Desktop |
| container never becomes healthy | `docker compose --env-file ../.env logs --tail 30 sqlserver`; often a weak password or a SQL error in a DDL script |
| new columns missing after a DDL change | existing tables are skipped by the guards: `down -v`, then `up -d` |
| password change has no effect | the password is stored in the database volume on first start: `down -v`, then `up -d` |
| `Can't open lib 'ODBC Driver 18 for SQL Server'` | install the ODBC driver (see Prerequisites) |
| `SQL file not found: …` | check the exact file name in `pipeline_dimensional_data/queries/` (e.g. a hidden `.txt` extension) |
| git refuses to merge: "untracked working tree files would be overwritten" | delete your local copies of the files that the merged PR added, then `git merge origin/main` |
