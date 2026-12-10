#!/bin/bash
# DS 206 - Group Project 2 - Group 5
# Container entrypoint: starts SQL Server, waits until it accepts connections,
# then runs the DDL scripts from /infrastructure_initiation in dependency order.
# The scripts are idempotent, so this is safe on every container start.

set -euo pipefail

SCRIPTS_DIR="/infrastructure_initiation"
SCRIPTS=(
  "dimensional_db_creation.sql"
  "staging_raw_table_creation.sql"
  "dimensional_db_table_creation.sql"
)
DONE_FLAG="/tmp/ds206_init_done"
rm -f "$DONE_FLAG"

# sqlcmd lives in mssql-tools18 on SQL Server 2022 images (mssql-tools on older ones)
if [ -x /opt/mssql-tools18/bin/sqlcmd ]; then
  SQLCMD=(/opt/mssql-tools18/bin/sqlcmd -C)   # -C: trust the self-signed certificate
else
  SQLCMD=(/opt/mssql-tools/bin/sqlcmd)
fi
SQLCMD+=(-S localhost -U sa -P "$MSSQL_SA_PASSWORD" -b)

# 1. Start SQL Server in the background
/opt/mssql/bin/sqlservr &
SQL_PID=$!

# Forward stop signals so `docker compose down` shuts SQL Server down cleanly
trap 'kill -TERM "$SQL_PID" 2>/dev/null; wait "$SQL_PID"; exit 0' TERM INT

# 2. Wait until it accepts connections (max ~120 s)
echo "[init_db] Waiting for SQL Server to start..."
for i in $(seq 1 60); do
  if "${SQLCMD[@]}" -Q "SELECT 1" > /dev/null 2>&1; then
    echo "[init_db] SQL Server is up."
    break
  fi
  if [ "$i" -eq 60 ]; then
    echo "[init_db] ERROR: SQL Server did not start in time." >&2
    exit 1
  fi
  sleep 2
done

# 3. Run the DDL scripts in order (-I = QUOTED_IDENTIFIER ON, needed for filtered indexes)
for script in "${SCRIPTS[@]}"; do
  echo "[init_db] Running ${script} ..."
  "${SQLCMD[@]}" -I -i "${SCRIPTS_DIR}/${script}"
done

touch "$DONE_FLAG"
echo "[init_db] ORDER_DDS initialisation complete."

# 4. Keep the container alive as long as SQL Server runs
wait "$SQL_PID"
