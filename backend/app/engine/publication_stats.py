"""Bounded publication statistics backed by a temporary SQLite product store."""
from contextlib import closing
import math
import sqlite3
import sys

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import category_index as category, common_basket as common
from .bounded_product_index import memory
from .product_index import link_passes

COLUMNS = ("period", "sub_category_number", "key", "valid", "relative", "is_outlier", "price")
RETAINED = "valid AND NOT outlier AND relative > 0"


class ProductStore:
    def __init__(self, db, max_bytes):
        self.db = db
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA temp_store=FILE")
        db.execute("PRAGMA cache_size=-8192")
        db.execute("PRAGMA temp.cache_size=-2048")
        page = db.execute("PRAGMA page_size").fetchone()[0]
        db.execute(f"PRAGMA max_page_count={max_bytes // page}")
        db.create_function("log_price", 1, math.log, deterministic=True)
        db.execute("""CREATE TABLE products (
            period TEXT, item TEXT, key TEXT, valid INTEGER, relative REAL, outlier INTEGER, price REAL,
            PRIMARY KEY(period,item,key)
        ) WITHOUT ROWID""")

    def load(self, paths, *, first, last, batch_rows, disk_check):
        for path in paths:
            division = path.stem.partition("=")[2]
            with closing(pq.ParquetFile(path, pre_buffer=False, buffer_size=65536)) as parquet:
                period_column = parquet.schema.names.index("period")
                groups = []
                for index in range(parquet.num_row_groups):
                    stats = parquet.metadata.row_group(index).column(period_column).statistics
                    if not stats or not stats.has_min_max or not (stats.max < first or stats.min > last):
                        groups.append(index)
                self._load_batches(parquet.iter_batches(batch_size=batch_rows, columns=COLUMNS,
                                                        row_groups=groups, use_threads=False),
                                   first, last, division, path, disk_check)
            pa.default_memory_pool().release_unused()
            rss, peak = memory()
            print(f"publication product input {path.name}: RSS={rss} MiB, peak={peak} MiB",
                  file=sys.stderr, flush=True)

    def _load_batches(self, batches, first, last, division, path, disk_check):
        for batch in batches:
            data = batch.to_pydict()
            def rows():
                for month, item, key, valid, relative, outlier, price in zip(*(data[col] for col in COLUMNS)):
                    if not isinstance(month, str):
                        raise ValueError(f"Invalid product month in {path}")
                    if not first <= month <= last:
                        continue
                    if (not isinstance(item, str) or len(item) != 7 or not item.isdigit()
                            or item[:2] != division or not isinstance(key, str)
                            or valid is None or outlier is None
                            or price is None or not math.isfinite(price) or price <= 0
                            or (relative is not None and (not math.isfinite(relative) or relative <= 0))):
                        raise ValueError(f"Invalid monthly product row in {path}")
                    yield month, item, key, valid, relative, outlier, price
            try:
                self.db.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?)", rows())
            except sqlite3.IntegrityError as error:
                raise ValueError("Duplicate period/item/product key") from error
            self.db.commit()
            disk_check()

    def statistics(self):
        rows = self.db.execute(f"""
            SELECT period,item,count(*),sum(valid),sum(valid AND outlier),
                   sum(CASE WHEN {RETAINED} THEN 1 ELSE 0 END),
                   avg(CASE WHEN {RETAINED} THEN log_price(relative) END),
                   avg(CASE WHEN {RETAINED} THEN relative*relative END)
            FROM products GROUP BY period,item
        """)
        return pd.DataFrame.from_records(rows, columns=["period", "item", "observed_series", "valid_series",
                                                        "outliers", "size", "mean", "squares"]).set_index(["period", "item"])

    def categories(self, stats, context, settings, leaves, names):
        def distinct(month, division, used):
            bound = f"{int(division) + 1:02d}"
            observed = self.db.execute("SELECT count(DISTINCT key) FROM products WHERE period=? AND item>=? AND item<?",
                                       (month, division, bound)).fetchone()[0]
            self.db.execute("CREATE TEMP TABLE IF NOT EXISTS selected(item TEXT PRIMARY KEY)")
            self.db.execute("DELETE FROM selected")
            self.db.executemany("INSERT INTO selected VALUES (?)", ((item,) for item in used))
            tracked = self.db.execute(f"""SELECT count(DISTINCT key) FROM products JOIN selected USING(item)
                                         WHERE period=? AND products.item>=? AND products.item<? AND {RETAINED}""",
                                      (month, division, bound)).fetchone()[0]
            return observed or None, tracked

        return category.results_from_stats(stats.observed_series, stats.valid_series[stats.valid_series.gt(0)],
                                           stats.outliers[stats.outliers.gt(0)], stats.loc[stats["size"].gt(0), ["size", "mean"]],
                                           sorted(set(stats.index.get_level_values(0))), distinct, context, settings, leaves, names)

    def validate_links(self, report, stats, previous, current, settings, at_reference):
        used = set()
        first_check = None
        eligible = report.index if at_reference else report.index[report.included]
        for item in eligible:
            left = stats.valid_series.get((previous, item), 0)
            right = stats.valid_series.get((current, item), 0)
            count = stats["size"].get((current, item), 0)
            if at_reference and (not left or not right or not link_passes(count, left, right, settings)
                                 or pd.isna(report.at[item, "weight_pct"])):
                continue
            if not at_reference and count != report.at[item, "current_n_matched"]:
                raise ValueError(f"Retained product count disagrees with item link for {item}")
            pairs = self.db.execute("""SELECT a.price,b.price,b.relative,b.outlier
                FROM products a JOIN products b ON b.item=a.item AND b.key=a.key AND b.period=?
                WHERE a.period=? AND a.item=? AND a.valid AND b.valid""", (current, previous, item))
            checked = retained = 0
            log_band = math.log(settings.band)

            def independent():
                nonlocal checked, retained
                for prior, now, relative, outlier in pairs:
                    checked += 1
                    log_ratio = math.log(now) - math.log(prior)
                    if not math.isclose(relative or 0, now / prior, rel_tol=1e-12, abs_tol=1e-12):
                        raise ValueError(f"Product relative disagrees with adjacent prices for {item}")
                    if not math.isclose(abs(log_ratio), log_band, rel_tol=0, abs_tol=1e-12) and bool(outlier) != (abs(log_ratio) > log_band):
                        raise ValueError(f"Product outlier flag disagrees with adjacent prices for {item}")
                    if not outlier:
                        retained += 1
                        yield log_ratio

            with closing(pairs):
                total = math.fsum(independent())
            if not retained or retained != count or not link_passes(retained, left, right, settings):
                raise ValueError(f"Independent matching check failed for {item}")
            engine = math.exp(float(stats["mean"].at[(current, item)])) if at_reference else report.at[item, "relative"]
            jevons = math.exp(total / retained)
            if not math.isclose(jevons, engine, rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError(f"Independent Jevons check failed for {item}")
            used.add(item)
            if first_check is None:
                denominator = left if settings.link_base == "prev" else max(left, right)
                first_check = {"code": item, "pairs": retained, "outliers_excluded": checked - retained,
                               "required_pairs": max(1, math.ceil(settings.link_share * denominator)),
                               "price_relative": jevons, "engine_relative": engine}
        return used, first_check

    def comparison(self, stats, items, leaves, previous, current, settings, source_groups, *, audit=None,
                   observed_through=None):
        counts = stats[["observed_series", "valid_series"]]
        at_reference = current == settings.reference
        if pd.Period(current, freq="M") != pd.Period(previous, freq="M") + 1 or current < settings.reference:
            raise ValueError("Comparison requires adjacent product months at or after the engine reference")
        selected = items.loc[items.period.isin([previous, current])]
        report = common.compare_from_counts(selected, counts, leaves, previous, current)
        if not at_reference:
            if "bridged_from" in selected:
                bridges = set(selected.loc[selected.period.eq(current) & selected.bridged_from.notna(), "sub_category_number"])
                report.loc[report.index.isin(bridges), ["included", "relative", "reason"]] = False, np.nan, "nonadjacent_bridge"
        used, independent = self.validate_links(report, stats, previous, current, settings, at_reference)
        if at_reference:
            # Phase 2 emits no item level before the reference and forces the
            # reference row to 100. Use independently validated direct links.
            report["included"] = report.index.isin(used)
            reference_rows = selected.loc[selected.period.eq(current)].set_index("sub_category_number")
            if used - set(reference_rows.index) or not reference_rows.reindex(sorted(used)).comparable.eq(True).all():
                raise ValueError("Reference month is missing comparable item rows")
            for item in used:
                if reference_rows.at[item, "n_matched"] != stats["size"].at[(current, item)]:
                    raise ValueError(f"Reference item match count disagrees for {item}")
                report.at[item, "relative"] = math.exp(stats["mean"].at[(current, item)])
                report.at[item, "reason"] = ""
        report["jevons_relative"] = report["relative"]
        current_stats = stats.loc[current] if current in stats.index.get_level_values(0) else stats.iloc[:0]
        report["relative"] = report.index.to_series().map(current_stats.squares.pow(0.5)).where(report.included)
        result = common.summarize(report)
        common_weight = result["common_weight_pct"]
        report["contribution_pp"] = (100 * report.weight_pct * (report.relative - 1) / common_weight
                                     if common_weight else np.nan)
        groups = [dict(group=code, contribution_pp=math.fsum(rows.contribution_pp.dropna()), **common.summarize(rows))
                  for code, rows in report.groupby("group") if code in set(leaves.code.str[:2])]
        if common_weight and not math.isclose(math.fsum(row["contribution_pp"] for row in groups), result["monthly_pct"],
                                              rel_tol=1e-12, abs_tol=1e-10):
            raise ValueError("Group contributions do not reproduce headline")
        expected = set(leaves.code.str[:2])
        failures = {code: "not_requested" for code in expected - source_groups.keys()}
        failures.update({code: source["status"] for code, source in source_groups.items()
                         if source["status"] not in {"ok", "no_classified_prices"}})
        actual = max((source.get("last_observed_by_month", {}).get(current) for source in source_groups.values()
                      if source.get("last_observed_by_month", {}).get(current)), default=None)
        actual = actual or observed_through
        partial = (actual is None or actual < str(pd.Period(current).end_time.date()) or bool(failures)
                   or (audit is not None and not audit["calendar_verified"]))
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS selected(item TEXT PRIMARY KEY)")
        self.db.execute("DELETE FROM selected")
        self.db.executemany("INSERT INTO selected VALUES (?)", ((item,) for item in used))
        distinct = self.db.execute(f"""SELECT count(DISTINCT key) FROM products JOIN selected USING(item)
                                      WHERE period=? AND {RETAINED}""", (current,)).fetchone()[0]
        result.update(previous=previous, current=current, observed_through=actual, source_failures=failures,
                      status="partial_window" if partial else "provisional" if used else "no_comparable_items",
                      excluded_items=int((~report.included).sum()),
                      missing_groups=[{"code": row["group"], "missing_weight_pct": row["basket_weight_pct"] - row["common_weight_pct"]}
                                      for row in groups if not math.isclose(row["basket_weight_pct"], row["common_weight_pct"], abs_tol=1e-10)],
                      source_audit=audit, tracked_product_series=distinct if used else None,
                      engine_month_complete=bool(used and report.loc[report.included, "current_is_complete"].eq(True).all()),
                      method="root_mean_square", independent_item_check=independent,
                      independent_total_check=common.check_total(report, result), reference_period=settings.reference)
        return report, groups, result
