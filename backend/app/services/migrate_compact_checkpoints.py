"""Clone compatible Phase 4.1 checkpoints without rewriting the original state."""
from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pyarrow.parquet as pq

from ..engine import product_index as pi
from .incremental_index import REPO, checkpoint, configuration, durable_tree, sync_dir
from .index_checkpoints import read_json, valid_inventory

BASELINE = "309b5cc"
ENGINE_PATH = "backend/app/engine/bounded_product_index.py"


@contextmanager
def read_lease(root):
    with (root / "run.lock").open("rb") as lock:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBRLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield


def compatible_configuration(old, new, baseline_source):
    names = old["input_contract"].keys()
    if names != new["input_contract"].keys():
        return False
    filename = Path(ENGINE_PATH).name
    baseline = baseline_source.replace(b"\r\n", b"\n")
    allowed = {sha256(content).hexdigest() for content in (baseline_source, baseline, baseline.replace(b"\n", b"\r\n"))}
    return (old["input_contract"][filename] in allowed and
            (old | {"input_contract": old["input_contract"] | {filename: new["input_contract"][filename]}}) == new)


def clone_file(source, destination):
    if Path(source).suffix == ".parquet":
        os.link(source, destination)
    else:
        shutil.copy2(source, destination)
    return destination


def validate_columns(path, columns):
    if not set(columns).issubset(pq.read_schema(path).names):
        raise ValueError(f"Incompatible Parquet schema: {path.name}")


def migrate(source, target):
    source, target = source.resolve(), target.resolve()
    if source.is_relative_to(target) or target.is_relative_to(source) or target.exists():
        raise ValueError("Use a new, disjoint state root on the same filesystem")
    with read_lease(source):
        pending = source / ".pending"
        if (pending / "candidate-id").exists():
            raise ValueError("An interrupted activation must be resolved using the original release")
        plan = read_json(pending / "plan.json")
        seal = read_json(pending / "extraction.json")
        window = plan["window"]
        new = configuration(window["base"])
        baseline = subprocess.check_output(["git", "show", f"{BASELINE}:{ENGINE_PATH}"], cwd=REPO)
        if plan["format"] != 1 or not compatible_configuration(plan["configuration"], new, baseline):
            raise ValueError("The old configuration is outside the proven Phase 4.1 storage migration")
        if not valid_inventory(pending / "extract", seal["files"]):
            raise ValueError("Invalid sealed extraction")
        for name in seal["files"]:
            validate_columns(pending / "extract" / name, pi.READ_COLUMNS)
        expected_sources = plan["provider"].get("sources")
        if expected_sources and set(expected_sources) != seal["sources"].keys():
            raise ValueError("Source scope differs from checkpoint")
        divisions = []
        for division in sorted((pending / "divisions").glob("*/result.json")):
            code = division.parent.name
            record = read_json(division)
            expected = {key: value for key, value in seal["fingerprints"].items() if key.endswith("/" + code)}
            if (not re.fullmatch(r"0[1-9]|1[0-3]", code) or not expected or expected != record["inputs"]
                    or f"item_index_month/division={code}.parquet" not in record["files"]
                    or not valid_inventory(division.parent, record["files"])):
                raise ValueError(f"Invalid division checkpoint {code}")
            validate_columns(division.parent / "item_index_month" / f"division={code}.parquet", pi.ITEM_COLUMNS)
            product = division.parent / "product_prices_month" / f"division={code}.parquet"
            if product.is_file():
                validate_columns(product, pi.PRODUCT_COLUMNS)
            divisions.append(code)
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="phase42-clone-", dir=target.parent) as temporary:
            candidate = Path(temporary) / "state"
            output = candidate / ".pending"
            output.mkdir(parents=True)
            shutil.copytree(pending / "extract", output / "extract", copy_function=clone_file)
            for code in divisions:
                shutil.copytree(pending / "divisions" / code, output / "divisions" / code, copy_function=clone_file)
            checkpoint(output / "extraction.json", seal)
            checkpoint(output / "plan.json", plan | {"configuration": new})
            pointer = source / "current.json"
            if pointer.is_file():
                version = read_json(pointer)["version"]
                if not re.fullmatch(r"[a-f0-9]{32}", version):
                    raise ValueError("Invalid current engine version")
                shutil.copytree(source / "versions" / version, candidate / "versions" / version, copy_function=clone_file)
                shutil.copy2(pointer, candidate / "current.json")
            durable_tree(candidate)
            candidate.rename(target)
            sync_dir(target.parent)
        return {"divisions": divisions, "sources": sorted(seal["sources"]), "window": window}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--target", required=True, type=Path)
    args = parser.parse_args()
    if args.target.resolve().is_relative_to(REPO):
        parser.error("--target must be outside the checkout")
    print(json.dumps(migrate(args.source, args.target), indent=2))


if __name__ == "__main__":
    main()
