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
