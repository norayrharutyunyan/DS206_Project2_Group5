"""CLI entrypoint: python main.py --start_date=YYYY-MM-DD --end_date=YYYY-MM-DD"""
import argparse
import sys
from datetime import date

from pipeline_dimensional_data.flow import DimensionalDataFlow


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the ORDER_DDS dimensional data pipeline.")
    parser.add_argument("--start_date", required=True, type=date.fromisoformat,
                        help="first day of the fact load window (YYYY-MM-DD)")
    parser.add_argument("--end_date", required=True, type=date.fromisoformat,
                        help="last day of the fact load window (YYYY-MM-DD), inclusive")
    args = parser.parse_args(argv)
    if args.start_date > args.end_date:
        parser.error("--start_date must not be after --end_date")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    flow = DimensionalDataFlow()
    result = flow.exec(args.start_date, args.end_date)
    print(f"execution_id={flow.execution_id} success={result['success']}")
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())