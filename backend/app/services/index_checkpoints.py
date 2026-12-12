"""Disk accounting and durable checkpoint primitives for the incremental engine."""
from hashlib import sha256
from itertools import chain
import json
import os
import shutil
import sys
import time


MIB = 2**20


def log(event, **details):
    print(json.dumps({"event": event, **details}, sort_keys=True), file=sys.stderr, flush=True)


def allocated(stat):
    return stat.st_blocks * 512 if hasattr(stat, "st_blocks") else stat.st_size


def usage(paths, *, physical=True, seen=None):
    if seen is None:
        seen = set()
    result = {}
    for root in paths:
        total = 0
        if root.exists():
            entries = chain((root,), root.rglob("*")) if root.is_dir() else (root,)
            for entry in entries:
                stat = entry.lstat()
                key = (stat.st_dev, stat.st_ino)
                if key not in seen:
                    seen.add(key)
                    total += allocated(stat) if physical else (stat.st_size if entry.is_file() else 0)
        result[root.name] = total
    return result


class DiskBudget:
    def __init__(self, root, limit, free_floor):
        self.root = root
        self.limit = limit
        self.free_floor = free_floor
        self.peak = 0
        self.temporary_peak = 0
        self.minimum_free_observed = None
        self.context = {}
        self.last_check = 0.0
        self.scratch_reserved = 0
        self.last_details = {}

    def measure(self):
        parts = usage((self.root / "versions", self.root / "archive", self.root / ".pending"))
        free = shutil.disk_usage(self.root).free
        self.minimum_free_observed = free if self.minimum_free_observed is None else min(self.minimum_free_observed, free)
        used = sum(parts.values())
        self.peak = max(self.peak, used)
        archive_work = self.root / "archive" / ".work"
        if archive_work.exists():
            seen = set()
            usage((self.root / "versions", self.root / "archive" / "versions"), seen=seen)
            temporary = sum(usage((self.root / ".pending", archive_work), seen=seen).values())
        else:
            temporary = parts[".pending"]
        self.temporary_peak = max(self.temporary_peak, temporary)
        return {"allocated_bytes": used, "versions_bytes": parts["versions"], "pending_bytes": parts[".pending"], "archive_bytes": parts["archive"],
                "budget_bytes": self.limit, "filesystem_free_bytes": free, "minimum_free_bytes": self.free_floor,
                "scratch_reserved_bytes": self.scratch_reserved,
                "accounting": "allocated_blocks" if hasattr(self.root.stat(), "st_blocks") else "apparent_bytes"}

    def fail(self, condition, details):
        payload = {"condition": condition, **self.context, **details}
        log("disk_budget_exceeded", **payload)
        raise OSError(f"Incremental disk budget exceeded: {condition}; {json.dumps(payload, sort_keys=True)}")

    def __call__(self, extra=0):
        self.last_check = time.monotonic()
        details = self.measure()
        self.last_details = details
        details["additional_bytes"] = extra
        if details["allocated_bytes"] + extra > self.limit:
            self.fail("allocated_bytes + additional_bytes > budget_bytes", details)
        if details["filesystem_free_bytes"] - extra < self.free_floor:
            self.fail("filesystem_free_bytes - additional_bytes < minimum_free_bytes", details)
        return details

    def scratch(self, maximum_mib):
        details = self()
        available = min(self.limit - details["allocated_bytes"],
                        details["filesystem_free_bytes"] - self.free_floor)
        scratch_mib = min(maximum_mib, available // MIB)
        self.scratch_reserved = scratch_mib * MIB
        if scratch_mib < 1:
            self.fail("available scratch capacity < 1 MiB", details | {"available_scratch_bytes": available})
        log("scratch_limit", **self.context, **(details | {"scratch_reserved_bytes": self.scratch_reserved}))
        return scratch_mib

    def during_calculation(self, force=False):
        if force or time.monotonic() - self.last_check >= 1:
            self()

    def breakdown(self):
        names = ("extract", "captures", "partition-work", "metadata.sqlite", "divisions", "version", "work")
        paths = (self.root / "versions", *(self.root / ".pending" / name for name in names))
        return usage(paths)


def digest_file(path):
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inventory(root, name="*.parquet"):
    return {path.relative_to(root).as_posix(): digest_file(path)
            for path in sorted(root.rglob(name)) if path.is_file()}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def valid_inventory(root, expected):
    return isinstance(expected, dict) and inventory(root) == expected
