"""Flow configuration file.
Includes the path to the data and the mapping between excel
sheet names and the corresponding database staging table names
"""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_FILE = PROJECT_ROOT / "data" / "raw_data_source.xlsx"
STAGING_TABLES = {
    "Categories": "staging_raw_Categories",
    "Customers": "staging_raw_Customers",
    "Employees": "staging_raw_Employees",
    "OrderDetails": "staging_raw_OrderDetails",
    "Orders": "staging_raw_Orders",
    "Products": "staging_raw_Products",
    "Region": "staging_raw_Region",
    "Shippers": "staging_raw_Shippers",
    "Suppliers": "staging_raw_Suppliers",
    "Territories": "staging_raw_Territories",
}
STAGING_SCHEMA = "dbo"
MAX_INVALID_SHARE = 0.1
# Staging tables refreshed by date window (DELETE ... WHERE loaded_date BETWEEN start_date AND end_date).
# Their loaded_date is the order date. All other staging tables are reference data: always fully reloaded
# (TRUNCATE), because the dimensions need the complete source to detect changes and deletes.
WINDOWED_STAGING_TABLES = {"staging_raw_Orders", "staging_raw_OrderDetails"}

# Folder with the parametrized SQL scripts, and the schema of the dimensional tables
QUERIES_DIR = PROJECT_ROOT / "pipeline_dimensional_data" / "queries"
DIMENSIONAL_SCHEMA = "dbo"

# Dimension tasks IN LOAD ORDER (a dimension must load before any dimension that looks up its _SK).
# Every key except task_name is passed to the script as a {placeholder}; the script file is <task_name>.sql.
DIMENSION_TASKS = [
    {"task_name": "update_dim_categories",  "table_name": "DimCategories",  "staging_table": "staging_raw_Categories"},
    {"task_name": "update_dim_suppliers",   "table_name": "DimSuppliers",   "staging_table": "staging_raw_Suppliers"},
    {"task_name": "update_dim_region",      "table_name": "DimRegion",      "staging_table": "staging_raw_Region",
     "history_table": "DimRegion_History"},
    {"task_name": "update_dim_territories", "table_name": "DimTerritories", "staging_table": "staging_raw_Territories",
     "history_table": "DimTerritories_History"},
    {"task_name": "update_dim_products",    "table_name": "DimProducts",    "staging_table": "staging_raw_Products",
     "dk_sequence": "seq_DimProducts_DK"},
    {"task_name": "update_dim_shippers",    "table_name": "DimShippers",    "staging_table": "staging_raw_Shippers"},
    {"task_name": "update_dim_employees",   "table_name": "DimEmployees",   "staging_table": "staging_raw_Employees"},
    {"task_name": "update_dim_customers",   "table_name": "DimCustomers",   "staging_table": "staging_raw_Customers",
     "dk_sequence": "seq_DimCustomers_DK"},
]

# Fact tasks: run after all dimensions; they also receive start_date and end_date
FACT_TASKS = [
    {"task_name": "update_fact",       "table_name": "FactOrders", "staging_table": "staging_raw_OrderDetails"},
    {"task_name": "update_fact_error", "table_name": "fact_error", "staging_table": "staging_raw_OrderDetails"},
]

