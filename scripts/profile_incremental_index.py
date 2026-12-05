"""Benchmark Phase 3 in isolated processes using synthetic staged prices."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pandas as pd


def stage(root, final_day, products, correction=False, extend=True):
    day = date(2026, 10, 26)
    count = 0
    while day <= final_day:
        for source, item, label in (("01", "0111393", "Rice"), ("08", "0111393", "Rice remote"),
                                    ("08", "0831001", "Phone")):
            if not extend and day == final_day:
                continue
            output = root / f"source-{source}" / item[:2] / str(day) / "000.parquet"
            output.parent.mkdir(parents=True, exist_ok=True)
            price = 10.0 + day.month
            if correction and day == date(2026, 10, 30) and item.startswith("01"):
                price += 2
            pd.DataFrame({
                "date": [day] * products, "price": price,
                "product_name": [f"{label} model {index}" for index in range(products)],
                "store": source, "source_id": source, "category": source,
                "sub_category_number": item, "in_index": True,
            }).to_parquet(output, index=False)
            count += products
        day += timedelta(days=1)
    return root, count


def benchmark(work, products):
    day = date(2026, 11, 12)
    initial, initial_count = stage(work / "initial", day, products, extend=False)
    current, current_count = stage(work / "current", day, products)
    corrected, corrected_count = stage(work / "corrected", day, products, correction=True)
    cases = [
        ("initial", initial, initial_count, day - timedelta(days=1)),
        ("unchanged", initial, initial_count, day - timedelta(days=1)),
        ("new_day", current, current_count, day),
        ("historical_correction", corrected, corrected_count, day),
    ]
    results = {}
    for name, inputs, count, until in cases:
        for mode in ("full", "incremental"):
            command = [
                sys.executable, "-m", "backend.app.services.incremental_index", "--stage", str(inputs),
                "--state", str(work / mode), "--until", str(until), "--expected-observations", str(count),
                "--confirm-extraction-complete", "--scratch-mib", "64", "--disk-mib", "256",
            ]
            if mode == "full":
                command.append("--full")
            result = subprocess.run(command, capture_output=True, encoding="utf-8")
            if result.returncode:
                raise RuntimeError(result.stderr)
            report = json.loads(result.stdout)
            report["staged_rows"] = count
            results[f"{name}/{mode}"] = report
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--products", type=int, default=40, help="Series per source/item pair")
    options = parser.parse_args()
    if options.products < 1:
        parser.error("--products must be positive")
    with TemporaryDirectory(prefix="inflation-phase3-") as directory:
        print(json.dumps(benchmark(Path(directory), options.products), indent=2))


if __name__ == "__main__":
    main()
