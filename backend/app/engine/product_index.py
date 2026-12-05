"""
product_index.py - Task 3.4: product-level price index (specification v0.5).

Reads the daily prices written by the loading pipeline (task 2.1) and computes,
for every basket item (7-digit sub_category_number), a chained Jevons index per
month, week and day, with February 2026 = 100.

Steps (spec section 3):
  1. product key: cleaned name (fuel query date removed, hotel check-in date
     replaced by the booking lead time), unit price when Neslihan's
     product_quantity() reads a quantity (quantity removed from the key),
     otherwise shelf price. A series never mixes the two (R16, R18, R19).
  2. missing days: last price carried for up to 7 days, flagged (R9).
  3. period price: geometric mean of observed daily prices (R2); a product
     counts in a month with >= 5 observed days (1 for monthly sources) (R6).
     For a single day, the carried price is the day's price (flagged).
  4. relative to the previous period; outside [1/1.8, 1.8] = outlier (R10).
  5. item link = geometric mean of the matched relatives, computed only if the
     matched products reach LINK_SHARE of the larger product count (R20), or of
     the previous period's count with link_base="prev" (option, v0.6 proposal).
  6. chained index, 100 at the start of each segment; only the segment that
     starts at the reference period is comparable (R3, R5, R8).
     Option bridge_days (v0.6 proposal, off by default): when a link fails, the
     period gets no index (gap=True) and the chain waits for a later period that
     links directly to the last indexed one, up to bridge_days later (e.g. May
     to August over the June-July collection gap); a new segment starts only if
     no such bridge is found.
  7. change from the previous period, from index levels.
  8. is_complete = False until 7 days after the period ends (R17).

Read only: the pipeline output is never modified. Results go to <out>/index/.

Outputs in <prices>/index/: item_index_<period>/division=XX.parquet, product_prices_<period>/division=XX.parquet
(read a whole folder with pandas.read_parquet(folder)) and index_run_info.json.

Usage (from the repo root):
    python -m backend.app.engine.product_index --prices ..\\pipeline_output \\
        --unit-script ..\\unit_normalization_2026_EN.py [--since 2026-01-01] [--until ...]
        [--periods month week day] [--divisions 01 03] [--daily-products] [-v]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import re
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

__version__ = "0.2.1"
log = logging.getLogger("product_index")

READ_COLUMNS = ["date", "price", "product_name", "store", "source_id",
                "category", "sub_category_number", "in_index"]
PERIOD_TYPES = ("month", "week", "day")
DEFAULT_PERIODS = ("month", "week")         # day is optional: provisional and the heaviest


@dataclass
class Settings:
    reference: str = "2026-02"      # R3: February 2026 = 100
    min_days_month: int = 5         # R6
    min_days_monthly_source: int = 1
    band: float = 1.8               # R10: official 80 % rule
    link_share: float = 0.30        # R20
    link_base: str = "max"          # R20 denominator: "max" (v0.5) or "prev" (previous period only)
    bridge_days: int = 0            # 0 = no bridging (v0.5); e.g. 92 to bridge up to 3 months
    fill_days: int = 7              # R9 (rule of task 2.2)
    complete_after_days: int = 7    # R17
    periods: tuple = DEFAULT_PERIODS
    daily_products: bool = False
    extra: dict = field(default_factory=dict)


# ----------------------------------------------------------------- names and keys
_DOTTED_I = "i̇"
_FUEL_DATE = re.compile(r"\s*\|?\s*sorgu tarihi\s*:?\s*\d{4}-\d{2}-\d{2}")
_CHECKIN = re.compile(r"check-in (\d{4}-\d{2}-\d{2})")
_SPACES = re.compile(r"\s+")


def lower_tr(name: str) -> str:
    """Lowercase as Neslihan's normalize(): casefold, then fix the Turkish dotted i."""
    return str(name).casefold().replace(_DOTTED_I, "i").strip()


def key_text(text: str) -> str:
    """Spelling-insensitive text: accents removed, words only (as name_key in task 2.5)."""
    t = unicodedata.normalize("NFKD", text.replace("ı", "i"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+|\+\d+d", t))


def load_unit_module(path: str | None):
    """Import Neslihan's unit normalisation script (task 2.5) from a file path."""
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"unit script not found: {p}")
    spec = importlib.util.spec_from_file_location("unit_normalization", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for needed in ("product_quantity", "MEASURE", "PACK"):
        if not hasattr(mod, needed):
            raise AttributeError(f"{p.name} has no {needed}")
    return mod


def describe_names(names: pd.Series, unit_mod) -> pd.DataFrame:
    """One row per distinct product name: cleaned key text, price basis, quantity, unit.

    `names` holds distinct raw product names. The hotel lead time is applied later,
    per row, because it depends on the collection date.
    """
    low = names.map(lower_tr)
    low = low.str.replace(_FUEL_DATE, "", regex=True)                   # R19, fuel
    checkin = low.str.extract(_CHECKIN, expand=False)                    # R19, hotels
    low = low.str.replace(_CHECKIN, "check-in zzleadzz", regex=True)
    out = pd.DataFrame({"name": names.values, "low": low.values, "checkin": checkin.values})
    out["quantity"] = np.nan
    out["unit"] = ""
    out["status"] = "no_unit_script"
    stripped = out["low"]
    if unit_mod is not None:
        res = out["low"].map(lambda n: unit_mod.product_quantity(n))
        out["quantity"] = [float(q) if q is not None else np.nan for q, _, _ in res]
        out["unit"] = [u or "" for _, u, _ in res]
        out["status"] = [s for _, _, s in res]
        ok = (out["status"] == "ok") & (out["quantity"] > 0)
        # R18: the quantity leaves the key, so a package change continues the series
        no_qty = out["low"].str.replace(unit_mod.MEASURE, " ", regex=True)
        no_qty = no_qty.str.replace(unit_mod.PACK, " ", regex=True)
        stripped = np.where(ok, no_qty, out["low"])
    else:
        ok = pd.Series(False, index=out.index)
    out["basis"] = np.where(ok, "unit", "shelf")
    out["base_key"] = [key_text(s) for s in stripped]
    return out


def normalise_item_code(raw) -> str:
    """7-digit COICOP item code, as normalise_item_code() in tuik_config.py (official script):
    a 6-digit value regains its leading zero, "312117.0" is read as 312117, anything else is ""."""
    t = str(raw).strip() if raw is not None else ""
    if t.endswith(".0"):
        t = t[:-2]
    if not t.isdigit():
        return ""
    if len(t) == 6:
        t = "0" + t
    if len(t) != 7 or not ("01" <= t[:2] <= "13"):      # COICOP 2018 divisions 01-13 only
        return ""
    return t


# ----------------------------------------------------------------- reading
def day_files(prices_dir: Path, since: date | None, until: date | None) -> list[tuple[date, Path]]:
    files = []
    for part in sorted(prices_dir.glob("date=*/part-0.parquet")):
        d = date.fromisoformat(part.parent.name.split("=", 1)[1])
        if (since is None or d >= since) and (until is None or d <= until):
            files.append((d, part))
    return files


def read_days(files: list[tuple[date, Path]], divisions: set[str] | None = None) -> pd.DataFrame:
    """All days in one compact frame: text columns are categoricals built from integer codes
    assigned day by day, so each distinct text is stored once (54 million rows fit in ~1 GB)."""
    names: dict[str, int] = {}
    sources: dict[str, int] = {}
    src_attr: list[tuple] = []                        # (store, category, in_index) per source
    subs: dict[str, int] = {}
    cols = {"product_name": [], "source_id": [], "sub_category_number": [], "day": [], "price": []}
    for i, (d, part) in enumerate(files):
        df = pd.read_parquet(part, columns=READ_COLUMNS)
        df = df[df["price"] > 0]
        raw_sub = df["sub_category_number"].astype(str)
        norm_txt = {v: normalise_item_code(v) for v in pd.unique(raw_sub)}
        # Arabam supplies vehicle purchase listings, including some records
        # whose database classifications describe the vehicle's fuel instead.
        wrong_fuel = df["source_id"].eq("07_Transport/VehiclePrices/Arabam") & raw_sub.map(
            {raw: code in {"0722101", "0722201"} for raw, code in norm_txt.items()}
        )
        if wrong_fuel.any():
            log.warning("Excluded %d Arabam vehicle listings coded as motor fuel on %s", wrong_fuel.sum(), d)
            df, raw_sub = df.loc[~wrong_fuel], raw_sub.loc[~wrong_fuel]
        if divisions is not None:
            keep = raw_sub.map({v: c[:2] in divisions for v, c in norm_txt.items()}).to_numpy(bool)
            df, raw_sub = df[keep], raw_sub[keep]
        if df.empty:
            continue
        coded = {}
        for col, table in (("product_name", names), ("source_id", sources)):
            m = df[col].map(table)
            missing = m.isna()
            if missing.any():
                for v in pd.unique(df.loc[missing, col]):
                    table[v] = len(table)
                    if col == "source_id":
                        row = df[df["source_id"] == v].iloc[0]
                        src_attr.append((str(row["store"]), str(row["category"]), bool(row["in_index"])))
                m = df[col].map(table)
            coded[col] = m.to_numpy(np.int32)
        norm = {}
        for v in pd.unique(raw_sub):
            norm[v] = subs.setdefault(norm_txt[v], len(subs))
        cols["product_name"].append(coded["product_name"])
        cols["source_id"].append(coded["source_id"])
        cols["sub_category_number"].append(raw_sub.map(norm).to_numpy(np.int32))
        cols["day"].append(np.full(len(df), np.datetime64(d, "D").astype(np.int64), dtype=np.int32))
        cols["price"].append(df["price"].to_numpy(np.float64))
        if (i + 1) % 100 == 0:
            log.info("read %d/%d days (%s)", i + 1, len(files), d)
    if not cols["day"]:
        raise ValueError("no positive prices in the selected days")
    def take(c):
        a = np.concatenate(cols[c])
        cols[c] = None
        return a
    src = take("source_id")
    attr = pd.DataFrame(src_attr, columns=["store", "category", "in_index"])
    store_codes, store_cats = pd.factorize(attr["store"])
    cat_codes, cat_cats = pd.factorize(attr["category"])
    out = pd.DataFrame({
        "product_name": pd.Categorical.from_codes(take("product_name"), list(names)),
        "source_id": pd.Categorical.from_codes(src, list(sources)),
        "sub_category_number": pd.Categorical.from_codes(take("sub_category_number"), list(subs)),
        "store": pd.Categorical.from_codes(store_codes[src], list(store_cats)),
        "category": pd.Categorical.from_codes(cat_codes[src], list(cat_cats)),
        "in_index": attr["in_index"].to_numpy()[src],
        "day": take("day"),
        "price": take("price"),
    }, copy=False)
    log.info("read %d rows, %d distinct names, %d sources", len(out), len(names), len(sources))
    return out


def _texts(col: pd.Series, rows: np.ndarray) -> np.ndarray:
    """Text values of a categorical column at given row positions, without converting the column."""
    return np.asarray(col.cat.categories, dtype=object)[col.cat.codes.to_numpy()[rows]]


# ----------------------------------------------------------------- step 1: keys
def build_keys(raw: pd.DataFrame, desc: pd.DataFrame, name_keys: np.ndarray,
               name_key_code: np.ndarray) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Daily observations per product key, and one attribute row per key.

    Returns (daily, attrs): daily has kc (key code), day (days since 1970-01-01),
    logp and filled; attrs is indexed by kc. Strings are built once per key.
    """
    ncode = raw["product_name"].cat.codes.to_numpy()
    scode = raw["source_id"].cat.codes.to_numpy().astype(np.int64)
    sources = np.asarray(raw["source_id"].cat.categories, dtype=object)
    basis_unit = (desc["basis"].to_numpy() == "unit")[ncode]
    qty = desc["quantity"].to_numpy()[ncode]
    price = raw["price"].to_numpy(float)
    price = np.where(basis_unit, price / np.where(basis_unit, qty, 1.0), price)     # R16
    day = raw["day"].to_numpy().astype(np.int64)

    # Match within a source and COICOP item. Hotel names include the lead time (R19).
    nk = name_key_code[ncode].astype(np.int64)
    checkin = desc["checkin"].to_numpy()[ncode]
    hot = pd.notna(checkin)
    extra = np.array([], dtype=object)
    if hot.any():
        lead = pd.to_datetime(checkin[hot]).values.astype("datetime64[D]").astype(np.int64) - day[hot]
        hk = pd.Series([k.replace("zzleadzz", f"+{n}d", 1) for k, n in zip(name_keys[nk[hot]], lead)])
        hcode, huniq = pd.factorize(hk)
        nk[hot] = len(name_keys) + hcode
        extra = np.asarray(huniq, dtype=object)
    all_keys = np.concatenate([np.asarray(name_keys, dtype=object), extra])
    item_code = raw["sub_category_number"].cat.codes.to_numpy()
    series = pd.MultiIndex.from_arrays([scode, item_code, nk])
    key_code, key_pairs = pd.factorize(series)

    # R18: two sizes of one unit-price key on the same day -> keep sizes apart
    chk = pd.DataFrame({"k": key_code[basis_unit], "d": day[basis_unit], "q": qty[basis_unit]})
    many = chk.groupby(["k", "d"])["q"].nunique()
    split = np.unique(many[many > 1].index.get_level_values(0)) if len(many) else np.array([], int)
    is_split_row = np.isin(key_code, split)
    if len(split):
        qcode, quniq = pd.factorize(pd.Series(qty[is_split_row]).map("{:g}".format))
        kc = key_code.astype(np.int64)
        kc[is_split_row] = len(key_pairs) + kc[is_split_row] * len(quniq) + qcode
        key_code, _ = pd.factorize(kc)

    obs = pd.DataFrame({"kc": key_code.astype(np.int32), "day": day, "logp": np.log(price),
                        "row": np.arange(len(price))})
    g = obs.groupby(["kc", "day"], sort=False)
    daily = g["logp"].mean().reset_index()
    r = obs.groupby("kc")["row"].first().sort_index()
    rr = r.to_numpy()
    attrs = pd.DataFrame({
        "source_id": sources[scode[rr]],
        "store": _texts(raw["store"], rr),
        "category": _texts(raw["category"], rr),
        "sub_category_number": _texts(raw["sub_category_number"], rr),
        "in_index": raw["in_index"].to_numpy()[rr],
        "price_basis": desc["basis"].to_numpy()[ncode[rr]],
        "unit": desc["unit"].to_numpy()[ncode[rr]],
    }, index=r.index)
    key = pd.Series(attrs["source_id"].to_numpy() + "::" + all_keys[nk[rr]], index=r.index)
    sized = is_split_row[rr]
    if sized.any():
        key[sized] = key[sized] + "::" + pd.Series(qty[rr][sized], index=key.index[sized]).map("{:g}".format)
    attrs.insert(0, "key", key)
    daily["filled"] = False
    return daily, attrs


# ----------------------------------------------------------------- step 2: missing days
def carry_forward(daily: pd.DataFrame, fill_days: int, last_day: int) -> pd.DataFrame:
    """Carry each product's last price for up to `fill_days` days, flagged `filled`.

    Same rule as ffill(limit=7) in imputation.py (task 2.2), and also after a
    product's last price, up to the last day of data.
    """
    d = daily.sort_values(["kc", "day"]).reset_index(drop=True)
    nxt = d.groupby("kc", sort=False)["day"].shift(-1)
    gap = (nxt - d["day"] - 1).to_numpy()
    tail = (last_day - d["day"]).to_numpy()
    n_fill = np.where(np.isnan(gap), np.minimum(tail, fill_days), np.minimum(gap, fill_days))
    n_fill = np.clip(np.nan_to_num(n_fill), 0, None).astype(np.int64)
    if n_fill.sum() == 0:
        return d
    rep = np.repeat(np.arange(len(d)), n_fill)
    starts = np.repeat(np.cumsum(n_fill) - n_fill, n_fill)
    offs = np.arange(len(rep)) - starts + 1
    filled = pd.DataFrame({"kc": d["kc"].to_numpy()[rep], "day": d["day"].to_numpy()[rep] + offs,
                           "logp": d["logp"].to_numpy()[rep], "filled": True})
    return pd.concat([d, filled], ignore_index=True)


def fill_intervals(daily: pd.DataFrame, fill_days: int, last_day: int) -> pd.DataFrame:
    """Inclusive intervals of filled days. Observations take priority over fills."""
    observed = daily[["kc", "day"]].sort_values(["kc", "day"])
    start = observed.day.to_numpy() + 1
    next_day = observed.groupby("kc", sort=False).day.shift(-1).fillna(last_day + 1)
    end = np.minimum(next_day.to_numpy(dtype=np.int64) - 1, start + fill_days - 1)
    valid = end >= start
    return pd.DataFrame({"kc": observed.kc.to_numpy()[valid], "start": start[valid], "end": end[valid]})


def filled_period_counts(intervals: pd.DataFrame, ptype: str) -> pd.DataFrame:
    """Split a fill interval only at period boundaries, then count its days."""
    keys = intervals.kc.to_numpy()
    start, end = intervals.start.to_numpy(), intervals.end.to_numpy()
    pieces = []
    while len(start):
        periods = period_codes(start, ptype)
        if ptype == "week":
            boundary = periods * 7 + _MONDAY0 + 6
        else:
            boundary = (periods + 1).astype("datetime64[M]").astype("datetime64[D]").astype(np.int64) - 1
        stop = np.minimum(end, boundary)
        pieces.append(pd.DataFrame({"kc": keys, "p": periods, "days_filled": stop - start + 1}))
        remaining = stop < end
        keys, start, end = keys[remaining], stop[remaining] + 1, end[remaining]
    if not pieces:
        return pd.DataFrame({"kc": pd.Series(dtype=intervals.kc.dtype), "p": pd.Series(dtype="int64"),
                             "days_filled": pd.Series(dtype="int64")})
    return pd.concat(pieces, ignore_index=True).groupby(["kc", "p"], as_index=False).days_filled.sum()


# ----------------------------------------------------------------- periods (integer codes)
_MONDAY0 = 4          # 1970-01-05 (day 4) is a Monday


def period_codes(day: np.ndarray, ptype: str) -> np.ndarray:
    if ptype == "month":
        return day.astype("datetime64[D]").astype("datetime64[M]").astype(np.int64)
    if ptype == "week":
        return (day - _MONDAY0) // 7
    return day


def period_label(code: int, ptype: str) -> str:
    if ptype == "month":
        return str(np.datetime64(int(code), "M"))
    if ptype == "week":
        monday = pd.Timestamp(np.datetime64(int(code) * 7 + _MONDAY0, "D"))
        y, w, _ = monday.isocalendar()
        return f"{y}-W{w:02d}"
    return str(np.datetime64(int(code), "D"))


def period_last_day(code: int, ptype: str) -> int:
    if ptype == "month":
        return int(np.datetime64(int(code) + 1, "M").astype("datetime64[D]").astype(np.int64)) - 1
    if ptype == "week":
        return int(code) * 7 + _MONDAY0 + 6
    return int(code)


def reference_code(ref_month: str, ptype: str) -> int:
    """Period equal to 100: the reference month, its first full week (Monday) or its first day."""
    first = np.datetime64(ref_month + "-01", "D").astype(np.int64)
    if ptype == "month":
        return int(np.datetime64(ref_month, "M").astype(np.int64))
    if ptype == "week":
        return int(((first - _MONDAY0) + 6) // 7)
    return int(first)


def monthly_sources(daily: pd.DataFrame, attrs: pd.DataFrame) -> set[str]:
    """Sources observed on at most 3 days in a typical month (e.g. 06_Health)."""
    obs = daily.loc[~daily["filled"], ["kc", "day"]]
    src = attrs["source_id"].to_numpy()[obs["kc"].to_numpy()] if len(attrs) else np.array([])
    x = pd.DataFrame({"s": src, "day": obs["day"].to_numpy()}).drop_duplicates()
    x["m"] = period_codes(x["day"].to_numpy(), "month")
    per_month = x.groupby(["s", "m"]).size()
    med = per_month.groupby(level=0).median()
    n_months = per_month.groupby(level=0).size()
    # a source with a single month of data is just new (few days so far), not monthly
    return set(med[(med <= 3) & (n_months >= 2)].index)


# ----------------------------------------------------------------- steps 3-4: product prices
def product_prices(daily: pd.DataFrame, attrs: pd.DataFrame, ptype: str, s: Settings,
                   monthly: set[str], fills: pd.DataFrame | None = None) -> pd.DataFrame:
    pc = period_codes(daily["day"].to_numpy(), ptype)
    d = pd.DataFrame({"kc": daily["kc"].to_numpy(), "p": pc, "logp": daily["logp"].to_numpy(),
                      "filled": daily["filled"].to_numpy()})
    if ptype == "day":
        pp = d.groupby(["kc", "p"], sort=False).agg(logp=("logp", "mean"), days_filled=("filled", "sum")).reset_index()
        pp["days_observed"] = 1 - pp["days_filled"]
        pp["valid"] = True
    else:
        pp = (d[~d["filled"]].groupby(["kc", "p"], sort=False)
              .agg(logp=("logp", "mean"), days_observed=("logp", "size")).reset_index())
        fl = (filled_period_counts(fills, ptype) if fills is not None else
              d[d["filled"]].groupby(["kc", "p"]).size().rename("days_filled").reset_index())
        pp = pp.merge(fl, on=["kc", "p"], how="left")
        pp["days_filled"] = pp["days_filled"].fillna(0).astype(np.int64)
        if ptype == "month":
            mon = attrs["source_id"].isin(monthly).to_numpy()[pp["kc"].to_numpy()]
            need = np.where(mon, s.min_days_monthly_source, s.min_days_month)
            pp["valid"] = pp["days_observed"] >= need
        else:
            pp["valid"] = pp["days_observed"] >= 1
    prev = pp.loc[pp["valid"], ["kc", "p", "logp"]].rename(columns={"logp": "logp_prev"})
    prev["p"] = prev["p"] + 1
    pp = pp.merge(prev, on=["kc", "p"], how="left")
    pp["matched"] = pp["valid"] & pp["logp_prev"].notna()
    pp["log_rel"] = np.where(pp["matched"], pp["logp"] - pp["logp_prev"], np.nan)
    pp["is_outlier"] = pp["matched"] & (np.abs(pp["log_rel"]) > np.log(s.band))
    return pp


# ----------------------------------------------------------------- steps 5-8: item index
def item_index(pp: pd.DataFrame, attrs: pd.DataFrame, ptype: str, s: Settings, last_day: int) -> pd.DataFrame:
    a_item = attrs["sub_category_number"].to_numpy()
    v = pp[pp["valid"]].copy()
    v["item"] = a_item[v["kc"].to_numpy()]
    v["store"] = attrs["store"].to_numpy()[v["kc"].to_numpy()]
    v["unit_b"] = (attrs["price_basis"].to_numpy() == "unit")[v["kc"].to_numpy()]
    keys = ["item", "p"]
    cur = v.groupby(keys).agg(n_products=("kc", "size"), n_stores=("store", "nunique"),
                              n_unit_basis=("unit_b", "sum"))
    m = v[v["matched"]]
    good = m[~m["is_outlier"]]
    out = (cur.join(good.groupby(keys)["log_rel"].agg(["mean", "size"])
                    .rename(columns={"mean": "log_link", "size": "n_matched"}), how="left")
              .join(m.groupby(keys).size().rename("n_matched_all"), how="left")
              .join(m.groupby(keys)["is_outlier"].sum().rename("n_outliers"), how="left")
              .reset_index())
    for c in ("n_matched", "n_matched_all", "n_outliers", "n_unit_basis"):
        out[c] = out[c].fillna(0).astype(np.int64)
    first_attr = attrs.drop_duplicates("sub_category_number").set_index("sub_category_number")["in_index"]
    return finalize_item_index(out, first_attr, ptype, s, last_day, products=v)


def finalize_item_index(out, first_attr, ptype, s, last_day, products=None, bridge_lookup=None):
    prev_n = out[["item", "p", "n_products"]].rename(columns={"n_products": "n_prev"})
    prev_n["p"] = prev_n["p"] + 1
    out = out.merge(prev_n, on=["item", "p"], how="left")
    out["n_prev"] = out["n_prev"].fillna(0).astype(np.int64)
    out["n_new"] = out["n_products"] - out["n_matched_all"]
    out["n_gone"] = (out["n_prev"] - out["n_matched_all"]).clip(lower=0)
    out["link_ok"] = link_passes(out["n_matched"], out["n_prev"], out["n_products"], s)   # R20
    out["link"] = np.where(out["link_ok"], np.exp(out["log_link"]), np.nan)

    # chaining from the reference period (R3, R5, R8), with optional bridging over gaps
    ref = reference_code(s.reference, ptype)
    out = out[out["p"] >= ref].sort_values(["item", "p"]).reset_index(drop=True)
    out = chain(out, products, ptype, s, bridge_lookup=bridge_lookup)
    out["comparable"] = out["ref_p"] == ref
    out["change_prev"] = np.where(out["p"] == out["ref_p"], np.nan, (out["link"] - 1) * 100)
    out["bridged_from"] = out["anchor_p"].map(lambda c: period_label(c, ptype) if c >= 0 else None)
    labels = {c: period_label(c, ptype) for c in np.unique(np.concatenate([out["p"], out["ref_p"]]))}
    ends = {c: period_last_day(c, ptype) for c in out["p"].unique()}
    out["is_complete"] = out["p"].map(ends) + s.complete_after_days <= last_day
    out["period"] = out["p"].map(labels)
    out["ref_period"] = out["ref_p"].map(labels)
    out["category"] = out["item"].str[:2]
    out["in_index"] = out["item"].map(first_attr)
    out["sub_category_number"] = out["item"]
    out["period_type"] = ptype
    return out[ITEM_COLUMNS]


ITEM_COLUMNS = ["period_type", "period", "sub_category_number", "category", "in_index", "link", "link_ok",
                "index", "segment", "ref_period", "comparable", "change_prev", "gap", "bridged_from",
                "n_products", "n_prev", "n_matched", "n_new", "n_gone", "n_outliers", "n_stores",
                "n_unit_basis", "is_complete"]


def link_passes(n_matched, n_prev, n_products, s: Settings):
    """R20: enough matched products for a valid link. link_base "max" (v0.5) compares with
    the larger of the two product counts, "prev" with the previous period only, so that
    new products (e.g. a new source) do not break the chain: Jevons only uses matched ones."""
    base = n_prev if s.link_base == "prev" else np.maximum(n_prev, n_products)
    return (n_matched >= 1) & (n_matched >= s.link_share * base)


def bridge_periods(ptype: str, s: Settings) -> int:
    """Largest distance (in periods) a bridged link may span; 0 = no bridging."""
    if s.bridge_days <= 0 or ptype == "day":
        return 0
    return max(1, s.bridge_days // (30 if ptype == "month" else 7))


def chain(out: pd.DataFrame, v: pd.DataFrame, ptype: str, s: Settings, bridge_lookup=None) -> pd.DataFrame:
    """Chain the links of each item (rows sorted by item, period). Adds index, segment,
    ref_p, gap and anchor_p (period a bridged link starts from, -1 otherwise)."""
    max_d = bridge_periods(ptype, s)
    log_band = np.log(s.band)
    # rows of each (item, period), looked up directly: filtering a whole item per bridge
    # attempt took hours on large weekly items (division 13)
    if max_d and bridge_lookup is None:
        kc_all, lp_all = v["kc"].to_numpy(), v["logp"].to_numpy()
        rows_of = v.groupby(["item", "p"], sort=False).indices
    else:
        rows_of = {}
    items, ps = out["item"].to_numpy(), out["p"].to_numpy()
    ok_direct, ll_direct = out["link_ok"].to_numpy(), out["log_link"].to_numpy()
    n_prod = out["n_products"].to_numpy()
    n = len(out)
    index, segment, ref_p = np.full(n, np.nan), np.zeros(n, np.int64), np.zeros(n, np.int64)
    gap, anchor_p = np.zeros(n, bool), np.full(n, -1, np.int64)
    link, link_ok = out["link"].to_numpy().copy(), ok_direct.copy()
    n_matched, n_prev = out["n_matched"].to_numpy().copy(), out["n_prev"].to_numpy().copy()
    a = -1
    for i in range(n):
        if i == 0 or items[i] != items[i - 1]:
            seg, a = 0, -1
        p = ps[i]
        ok, ll = False, np.nan
        if a >= 0:
            if ps[a] == p - 1:
                ok, ll = bool(ok_direct[i]), ll_direct[i]
            elif p - ps[a] <= max_d:                      # bridged link: anchor -> p directly
                if bridge_lookup is None:
                    ra, rb = rows_of.get((items[i], ps[a]), []), rows_of.get((items[i], p), [])
                    _, ia, ib = np.intersect1d(kc_all[ra], kc_all[rb], assume_unique=True, return_indices=True)
                    rel = lp_all[np.asarray(rb)[ib]] - lp_all[np.asarray(ra)[ia]]
                    rel = rel[np.abs(rel) <= log_band]
                    matches, bridge_mean = len(rel), float(rel.mean()) if len(rel) else None
                else:
                    matches, bridge_mean = bridge_lookup(items[i], int(ps[a]), int(p), float(log_band))
                ok = bool(link_passes(matches, n_prod[a], n_prod[i], s))
                if ok:
                    ll = bridge_mean
                    anchor_p[i], n_matched[i], n_prev[i] = ps[a], matches, n_prod[a]
                    link[i] = np.exp(ll)
            link_ok[i] = ok
        if ok:
            index[i], segment[i], ref_p[i] = index[a] * np.exp(ll), seg, ref_p[a]
            a = i
        elif a >= 0 and max_d and p - ps[a] < max_d:      # wait for a later bridge
            gap[i], segment[i], ref_p[i] = True, seg, ref_p[a]
            link[i] = np.nan
        else:                                             # new segment (R5)
            seg += 1
            index[i], segment[i], ref_p[i] = 100.0, seg, p
            link[i], link_ok[i] = np.nan, False
            a = i
    out = out.copy()
    out["index"], out["segment"], out["ref_p"], out["gap"] = index, segment, ref_p, gap
    out["anchor_p"], out["link"], out["link_ok"] = anchor_p, link, link_ok
    out["n_matched"], out["n_prev"] = n_matched, n_prev
    return out
PRODUCT_COLUMNS = ["period_type", "period", "key", "store", "source_id", "sub_category_number",
                   "category", "in_index", "price_basis", "unit", "price", "days_observed",
                   "days_filled", "valid", "relative", "is_outlier", "is_complete"]


def finish_products(pp: pd.DataFrame, attrs: pd.DataFrame, ptype: str, s: Settings, last_day: int) -> pd.DataFrame:
    out = attrs.iloc[pp["kc"].to_numpy()].reset_index(drop=True)
    labels = {c: period_label(c, ptype) for c in pp["p"].unique()}
    ends = {c: period_last_day(c, ptype) for c in pp["p"].unique()}
    out["period"] = pp["p"].map(labels).to_numpy()
    out["period_type"] = ptype
    out["price"] = np.exp(pp["logp"].to_numpy())
    out["relative"] = np.exp(pp["log_rel"].to_numpy())
    for c in ("days_observed", "days_filled", "valid", "is_outlier"):
        out[c] = pp[c].to_numpy()
    out["is_complete"] = (pp["p"].map(ends) + s.complete_after_days <= last_day).to_numpy()
    return out[PRODUCT_COLUMNS]


# ----------------------------------------------------------------- driver
def build(prices_root: Path, unit_script: str | None = None, since: date | None = None,
          until: date | None = None, settings: Settings | None = None,
          out_dir: Path | None = None, write: bool = True, divisions: list[str] | None = None,
          input_files: list[tuple[date, Path]] | None = None, stage_callback=None) -> dict:
    """Compute the index. `divisions` (e.g. ["01", "03"]) limits the run to some COICOP
    divisions; their files replace those of earlier runs, the others are kept."""
    s = settings or Settings()
    def stage(event, **counts):
        if stage_callback is not None:
            stage_callback(event, **counts)

    t0 = time.perf_counter()
    if since is None:              # nothing before the month preceding the reference is needed
        since = (pd.Timestamp(s.reference + "-01") - pd.offsets.MonthBegin(1)).date()
    files = (day_files(Path(prices_root) / "prices", since, until) if input_files is None else
             [(day, path) for day, path in input_files if day >= since and (until is None or day <= until)])
    if not files:
        raise FileNotFoundError(f"no price files under {Path(prices_root) / 'prices'}")
    log.info("reading %d days (%s to %s)", len(files), files[0][0], files[-1][0])
    stage("read_days_begin", files=len(files))
    raw = read_days(files, set(divisions) if divisions else None)
    stage("read_days_done", observations=len(raw))
    last_day = int(np.datetime64(files[-1][0], "D").astype(np.int64))
    unit_mod = load_unit_module(unit_script)
    names = pd.Series(raw["product_name"].cat.categories)
    log.info("describing %d distinct product names", len(names))
    stage("describe_names_begin", distinct_names=len(names))
    desc = describe_names(names, unit_mod)
    name_key_code, name_keys = pd.factorize(desc["basis"] + "::" + desc["unit"] + "::" + desc["base_key"])
    name_keys = np.asarray(name_keys, dtype=object)

    parts = {pt: {"item_index": [], "product_prices": []} for pt in s.periods}
    out_root = Path(out_dir) if out_dir else Path(prices_root) / "index"
    if write:
        out_root.mkdir(parents=True, exist_ok=True)
        for pt in PERIOD_TYPES:                       # files of a previous run for these divisions
            for kind in ("product_prices", "item_index"):
                for f in (out_root / f"{kind}_{pt}").glob("division=*.parquet"):
                    if not divisions or f.stem.split("=")[1] in divisions:
                        f.unlink()
    all_monthly: set[str] = set()
    # products without a valid 7-digit item code cannot enter an item index (same as the
    # official CPI, which counts them as unclassified)
    sub_cats = np.asarray(raw["sub_category_number"].cat.categories, dtype=object)
    sub_codes = raw["sub_category_number"].cat.codes.to_numpy()
    uncl_by_source = {}
    missing_codes = np.flatnonzero(sub_cats == "")
    if len(missing_codes):
        missing = np.isin(sub_codes, missing_codes)
        counts = raw.loc[missing, "source_id"].value_counts()
        uncl_by_source = {str(k): int(v) for k, v in counts[counts > 0].items()}
    log.info("rows without a valid 7-digit item code: %d of %d, %d sources",
             sum(uncl_by_source.values()), len(raw), len(uncl_by_source))
    # items never cross COICOP divisions: process division by division (2-digit item prefix),
    # not by data folder, because multi-category scrapers put several divisions in one folder
    div_of_code = np.array([c[:2] for c in sub_cats], dtype=object)      # "" for unclassified
    div_codes, div_names = pd.factorize(div_of_code)
    division = div_codes[sub_codes] if len(div_names) > 1 else None
    classified = sorted(((k, cat) for k, cat in enumerate(div_names) if cat), key=lambda entry: entry[1])
    for position, (k, cat) in enumerate(classified):
        sub = raw if len(div_names) == 1 else raw[division == k]
        if position == len(classified) - 1:
            raw = None
        stage("build_keys_begin", observations=len(sub))
        daily, attrs = build_keys(sub, desc, name_keys, name_key_code)
        del sub
        observed_rows = len(daily)
        stage("carry_forward_begin", observed_rows=observed_rows, products=len(attrs))
        daily = carry_forward(daily, s.fill_days, last_day)
        stage("monthly_sources_begin", daily_rows=len(daily), filled_days=len(daily) - observed_rows)
        monthly = monthly_sources(daily, attrs)
        all_monthly |= monthly
        for ptype in s.periods:
            stage("product_prices_begin", kind=ptype, sources=len(monthly))
            pp = product_prices(daily, attrs, ptype, s, monthly)
            stage("item_index_begin", kind=ptype, product_rows=len(pp))
            ii = item_index(pp, attrs, ptype, s, last_day)
            stage("finish_products_begin", kind=ptype, item_rows=len(ii))
            parts[ptype]["item_index"].append(ii)
            if write:
                d = out_root / f"item_index_{ptype}"
                d.mkdir(parents=True, exist_ok=True)
                ii.to_parquet(d / f"division={cat}.parquet", index=False)
            if not write:
                parts[ptype]["product_prices"].append(finish_products(pp, attrs, ptype, s, last_day))
            elif ptype != "day" or s.daily_products:      # written now, one file per division
                d = out_root / f"product_prices_{ptype}"
                d.mkdir(parents=True, exist_ok=True)
                finish_products(pp, attrs, ptype, s, last_day).to_parquet(d / f"division={cat}.parquet",
                                                                          index=False)
            del pp
        log.info("division %s: %d products, %d daily rows", cat, len(attrs), len(daily))
        del daily, attrs
    del raw

    results = {}
    info = {"version": __version__, "run_at": datetime.now().isoformat(timespec="seconds"),
            "prices_root": str(prices_root), "first_day": str(files[0][0]), "last_day": str(files[-1][0]),
            "unit_script": unit_script, "settings": asdict(s), "divisions": divisions, "monthly_sources": sorted(all_monthly),
            "unclassified_rows_by_source": uncl_by_source,
            "periods": {}}
    for ptype in s.periods:
        idx = pd.concat(parts[ptype]["item_index"], ignore_index=True)
        prod = (pd.concat(parts[ptype]["product_prices"], ignore_index=True)
                if parts[ptype]["product_prices"] else pd.DataFrame(columns=PRODUCT_COLUMNS))
        results[ptype] = {"item_index": idx, "product_prices": prod}
        info["periods"][ptype] = {
            "items": int(idx["sub_category_number"].nunique()), "rows": int(len(idx)),
            "links_broken": int(((idx["segment"] > 1) & (idx["period"] == idx["ref_period"])).sum()),
            "links_bridged": int(idx["bridged_from"].notna().sum()),
            "gap_rows": int(idx["gap"].sum()),
            "items_comparable": int(idx.loc[idx["comparable"], "sub_category_number"].nunique())}
        if len(prod):
            info["periods"][ptype]["unit_basis_share_pct"] = round(100 * float((prod["price_basis"] == "unit").mean()), 1)
        info["periods"][ptype]["unit_basis_items_pct"] = round(
            100 * float(idx["n_unit_basis"].sum() / max(idx["n_products"].sum(), 1)), 1)
        log.info("%s: %s", ptype, info["periods"][ptype])
    info["seconds"] = round(time.perf_counter() - t0, 1)
    if write:
        (out_root / "index_run_info.json").write_text(json.dumps(info, indent=2, default=str), encoding="utf-8")
        log.info("written to %s in %.1f s", out_root, info["seconds"])
    stage("calculation_done")
    return {"results": results, "info": info}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Task 3.4 product-level price index")
    p.add_argument("--prices", required=True, help="pipeline output folder (contains prices/)")
    p.add_argument("--unit-script", help="path to unit_normalization_2026_EN.py (task 2.5)")
    p.add_argument("--out", help="output folder (default: <prices>/index)")
    p.add_argument("--since")
    p.add_argument("--until")
    p.add_argument("--periods", nargs="+", default=list(DEFAULT_PERIODS), choices=PERIOD_TYPES,
                   help="default: month week (add day for the provisional daily index)")
    p.add_argument("--link-share", type=float, default=0.30)
    p.add_argument("--link-base", choices=("max", "prev"), default="max",
                   help="R20 denominator: larger product count (v0.5) or previous period only")
    p.add_argument("--bridge-days", type=int, default=0,
                   help="bridge failed links over up to N days (e.g. 92); 0 = off (v0.5)")
    p.add_argument("--daily-products", action="store_true", help="also write daily product rows (large)")
    p.add_argument("--divisions", nargs="+", help="only these COICOP divisions, e.g. 01 03 (to save memory)")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    s = Settings(periods=tuple(a.periods), link_share=a.link_share, link_base=a.link_base,
                 bridge_days=a.bridge_days, daily_products=a.daily_products)
    build(Path(a.prices), a.unit_script, date.fromisoformat(a.since) if a.since else None,
          date.fromisoformat(a.until) if a.until else None, s, Path(a.out) if a.out else None,
          divisions=a.divisions)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
