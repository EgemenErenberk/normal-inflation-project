"""Benchmark one ordered daily partition using existing Parquet inputs."""
from argparse import ArgumentParser
from contextlib import closing
from datetime import date
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import time

import pyarrow as pa
import pyarrow.parquet as pq

from scripts import delta_observation_prototype as proto


SCHEMA = pa.schema(zip(proto.COLUMNS, [pa.date32(), pa.float64(), *([pa.string()] * 5), pa.bool_()]))


def synthetic_row(i):
    return (date(2026, 11, 12), 10.0 + (i % 1000) / 100, f"Item {i} 1 kg",
            "store", "store", "09", "0913101", True)


def generate(directory, count=160_000):
    directory.mkdir()
    for name in ("base", "fresh"):
        with pq.ParquetWriter(directory / f"{name}.parquet", SCHEMA, compression="zstd") as writer:
            for start in range(0, count, 2048):
                rows = [synthetic_row(i) for i in range(start, min(start + 2048, count))
                        if name == "base" or i not in {71, count // 2, count - 2}]
                if name == "fresh" and start == 0:
                    rows[20:20] = [synthetic_row(count + 1), synthetic_row(count + 2)]
                writer.write_table(pa.Table.from_pylist([dict(zip(proto.COLUMNS, row)) for row in rows], schema=SCHEMA))


def path_list(directory):
    if directory is None:
        return []
    if not directory.is_dir():
        raise ValueError(f"Not a directory: {directory}")
    paths = sorted(directory.glob("*.parquet"))
    if not paths:
        raise ValueError(f"No Parquet files: {directory}")
    return paths


def rss_mib():
    try:
        import resource
    except ImportError:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        counts = Counters()
        counts.cb = ctypes.sizeof(counts)
        process = ctypes.windll.kernel32.GetCurrentProcess
        process.restype = wintypes.HANDLE
        memory = ctypes.windll.psapi.GetProcessMemoryInfo
        memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not memory(process(), ctypes.byref(counts), counts.cb):
            raise ctypes.WinError()
        return counts.PeakWorkingSetSize / proto.MIB
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--generate-synthetic", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--base-dir", type=Path)
    group.add_argument("--base-file", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--fresh-dir", type=Path)
    group.add_argument("--fresh-file", type=Path)
    parser.add_argument("--temp-parent", type=Path)
    parser.add_argument("--mode", choices=["full", "level6", "delta"], default="delta")
    parser.add_argument("--disk-mib", type=int, default=128)
    parser.add_argument("--min-free-mib", type=int, default=256)
    args = parser.parse_args()
    if args.generate_synthetic:
        generate(args.generate_synthetic)
        return
    base = [args.base_file] if args.base_file else path_list(args.base_dir)
    fresh = [args.fresh_file] if args.fresh_file else path_list(args.fresh_dir)
    schema = proto.parquet_schema(fresh or base)
    with TemporaryDirectory(dir=args.temp_parent, prefix="delta-bench-") as temp:
        target = Path(temp) / "result"
        start, cpu = time.perf_counter(), time.process_time()
        with closing(proto.parquet_rows(fresh, schema, 2048)) as stream:
            result = proto.produce(target, base, stream, schema, mode=args.mode,
                                   disk_limit=args.disk_mib * proto.MIB, min_free=args.min_free_mib * proto.MIB)
        result.update(wall_seconds=time.perf_counter()-start, cpu_seconds=time.process_time()-cpu,
                      peak_rss_mib=rss_mib())
        # Independent output check, outside timing and write-phase RSS.
        sentinel = object()
        count = 0
        with closing(proto.read_result(target, base, schema, result)) as output, \
                closing(proto.parquet_rows(fresh, schema, 2048)) as expected:
            for left, right in zip_longest(output, expected, fillvalue=sentinel):
                if left is sentinel or right is sentinel or proto.row_key(left) != proto.row_key(right):
                    raise ValueError(f"Ordered observation difference at {count}")
                count += 1
        print(json.dumps(dict(result, observations=count, ordered_equal=True, requested=args.mode,
                              base_physical_bytes=sum(proto.allocated(p) for p in base),
                              source_physical_bytes=sum(proto.allocated(p) for p in fresh))))


if __name__ == "__main__":
    main()
