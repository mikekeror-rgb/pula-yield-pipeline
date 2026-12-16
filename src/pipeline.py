import sys
import fetch_data, load_raw, build_models, dq_report, geo

def main() -> int:
    steps = [fetch_data.main, load_raw.main, build_models.main, dq_report.main, geo.main]
    for step in steps:
        if step() != 0:
            return 1          # stop at the first failure
    return 0

if __name__ == "__main__":
    sys.exit(main())