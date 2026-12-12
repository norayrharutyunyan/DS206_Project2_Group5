"""Structured logger for the dimensional data pipeline.

Every log line includes the run's execution_id and is written both to
logs/logs_dimensional_data_pipeline.txt and to the terminal.
"""
import logging
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "logs_dimensional_data_pipeline.txt"

LOGGER_NAME = "dimensional_data_pipeline"
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(execution_id)s | %(funcName)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

def get_logger(execution_id: str) -> logging.LoggerAdapter:
    """Return the pipeline logger, tagged with this run's execution_id."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

        file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

    return logging.LoggerAdapter(logger, {"execution_id": execution_id})