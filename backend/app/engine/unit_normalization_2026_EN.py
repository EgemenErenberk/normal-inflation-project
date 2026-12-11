"""Calculate unit prices from project CSV files.

Single file: python3 unit_normalization_2026_EN.py input.csv output.csv
Directory: python3 unit_normalization_2026_EN.py datas normalized
Basket: python3 unit_normalization_2026_EN.py datas normalized --basket AI201_Week03_Category_Weights_2026_EN.xlsx
Excel support: python3 -m pip install openpyxl
Basket mode matches records against the supplied project item mappings.
Choose an output path outside the input directory. Existing files are preserved.
"""
import argparse
import csv
import re
import sys
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from itertools import chain
from pathlib import Path

NUMBER = r"\d+(?:[.,]\d+)?"
UNIT = r"kg|gr|g|mg|ml|cl|lt|l|litre|adet"
MEASURE = re.compile(
    rf"(?<![\w.,])(?:(?P<count>\d+)(?:\s*adet)?\s*[x×*]\s*)?"
    rf"(?P<amount>{NUMBER})\s*(?P<unit>{UNIT})(?!\w)"
)
PACK = re.compile(r"(?<!\w)(\d+)\s*['’]?\s*(?:li|lı|lu|lü)\b")
LOOSE = re.compile(r"\b(kg|adet|litre|lt|l)$")
PROMO = re.compile(r"\b(?:kampanya\w*|fırsat paketi|\d+\s*al\s*\d+\s*öde|money)\b")
FACTORS = {
    "mg": ("kg", Decimal("0.000001")),
    "g": ("kg", Decimal("0.001")),
    "gr": ("kg", Decimal("0.001")),
    "kg": ("kg", Decimal(1)),
    "ml": ("L", Decimal("0.001")),
    "cl": ("L", Decimal("0.01")),
    "lt": ("L", Decimal(1)),
    "l": ("L", Decimal(1)),
    "litre": ("L", Decimal(1)),
    "adet": ("adet", Decimal(1)),
}
FIELDS = ["normalized_quantity", "normalized_unit", "unit_price",
          "unit_price_unit", "normalization_status", "promotion_status"]
TL_MARKER = r"(?:₺|TRY|TL)"
PROMOTION_DEAL = re.compile(r"\b\d+\s*al\s*\d+\s*öde\b")
TARIFF_UNIT = re.compile(
    r"(?:\btl|₺)\s*/\s*(kwh|m[³3]|litre|biniş|geçiş|ilave km|kg|adet)\b",
    re.IGNORECASE,
)


class UnsupportedCSV(ValueError):
    """The file has no recognized product/price schema."""


def positive_decimal(value):
    try:
        number = Decimal((value or "").strip().replace(",", "."))
    except InvalidOperation:
        return None
    return number if number.is_finite() and number > 0 else None


@lru_cache(maxsize=65536)
def parse_price(value):
    text = str(value or "").strip().upper()
    text = re.sub(r"\s+(?:TEK FİYAT|\+\d+ FİYAT)$", "", text)
    has_marker = bool(re.search(TL_MARKER, text))
    text = re.sub(rf"^{TL_MARKER}\s*|\s*{TL_MARKER}$", "", text).strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d{1,2}", text):
        text = text.replace(".", "")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+\.\d{1,2}", text):
        text = text.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:[ .]\d{3})+", text) and (
        has_marker or " " in text or text.count(".") > 1
    ):
        text = text.replace(".", "").replace(" ", "")
    return positive_decimal(text) if re.fullmatch(NUMBER, text) else None


def known_units(item, name, row):
    if item is None:
        return None
    number = int(item[1:])
    if number in (70, 71, 72, 74, 78):
        tariff = TARIFF_UNIT.fullmatch((row.get("unit") or "").strip().casefold())
        if tariff:
            return {"kwh": "kWh", "m3": "m³", "litre": "L"}.get(tariff[1], tariff[1])
        return None
    if 116 <= number <= 123:
        tariff = TARIFF_UNIT.search(name)
        if tariff:
            return {"kwh": "kWh", "m3": "m³", "litre": "L"}.get(tariff[1], tariff[1])
        if number == 120 and ("tam" in name or "yolcu" in name):
            return "biniş"
        if number == 121 and "aylık" in name:
            return "ay"
        return None
    if number in (131, 132):
        period = name_key(row.get("period"))
        return "ay" if period in {"1_ay", "1 ay", "ay", "aylik", "monthly", "month"} else "paket"
    if 38 <= number <= 40:
        return "paket"
    if 41 <= number <= 66:
        if number == 65:
            return "hizmet"
        if number in (48, 60, 61, 62, 63, 66):
            return "çift"
        return "adet"
    if 79 <= number <= 93 or 112 <= number <= 115 or 124 <= number <= 130 or number in (
        133, 134, 135, 136, 144, 145, 147, 186
    ):
        return "adet"
    if 100 <= number <= 104:
        return "paket"
    if 105 <= number <= 111 or number in (143, 146):
        return "hizmet"
    if number in (138, 148):
        return "bilet"
    if number in (139, 140, 149):
        return "paket"
    if 150 <= number <= 153:
        return "yıl"
    if number == 154:
        return "ücret"
    if number == 155:
        return "dönem"
    if number == 162:
        return "gece" if "gecelik" in name else "rezervasyon"
    if 156 <= number <= 167:
        return "porsiyon"
    if 168 <= number <= 170 and "yillik" in name_key(name).split():
        return "yıl"
    return None


def product_quantity(name):
    measures = list(MEASURE.finditer(name))
    physical = [match for match in measures if match["unit"] != "adet"]
    packs = PACK.findall(name)
    if re.search(r"\byumurta\b", name) and len(packs) == 1:
        count = positive_decimal(packs[0])
        return count, "adet", "ok" if count is not None else "invalid_quantity"
    if len(physical) > 1 or len(packs) > 1:
        return None, "", "ambiguous_quantity"

    if physical:
        match = physical[0]
    elif len(measures) == 1 and not packs:
        match = measures[0]
    elif not measures and len(packs) == 1:
        count = positive_decimal(packs[0])
        return count, "adet", "ok" if count is not None else "invalid_quantity"
    elif not measures:
        loose = LOOSE.search(name)
        if loose:
            return Decimal(1), FACTORS[loose[0]][0], "ok"
        return None, "", "missing_quantity"
    else:
        return None, "", "ambiguous_quantity"

    unit, factor = FACTORS[match["unit"]]
    amount = positive_decimal(match["amount"])
    count = positive_decimal(match["count"] or "1")
    # An explicit multiplier gives the size of each pack. A separate count
    # followed by a weight is ambiguous unless the title supplies a multiplier.
    redundant_pack_count = match["count"] and packs == [match["count"]]
    if physical and ((packs and not redundant_pack_count) or len(measures) > 1):
        return None, "", "ambiguous_quantity"
    if amount is None or count is None:
        return None, "", "invalid_quantity"
    return amount * count * factor, unit, "ok"


def normalize(row, is_listing, price_column, item=None):
    name = row["product_name"].casefold().replace("i\u0307", "i").strip()
    currency = (row.get("Currency") or row.get("currency") or ("TRY" if not is_listing else "")).strip().upper()
    price = parse_price(row[price_column])

    if is_listing:
        quantity = positive_decimal(row["AreaM2"])
        unit = "m²"
        status = "ok" if quantity is not None else "invalid_area"
        promotion = "not_applicable"
    else:
        quantity, unit, status = product_quantity(name)
        promotion = "title_hint" if PROMO.search(name) else "unknown"
        if (row.get("is_discounted") or "").strip().casefold() in {"true", "1", "yes", "evet"}:
            promotion = "source_discount"
        count_unit = known_units(item, name, row)
        if count_unit:
            if unit == "adet" and count_unit in {"adet", "çift"}:
                unit = count_unit
            else:
                quantity, unit, status = Decimal(1), count_unit, "ok"
        elif item in {"P070", "P071", "P072", "P074", "P078", "P116", "P117",
                      "P118", "P119", "P120", "P121", "P122", "P123"}:
            quantity, unit, status = None, "", "unverified_tariff_unit"
        # Çağrı's unit column names a unit, but does not give the package size.
        # Use it to flag conflicting mass/volume units, without defaulting to 1.
        source_unit = (row.get("unit") or "").strip().casefold()
        if price_column == "price_tl" and status == "ok":
            declared_unit = FACTORS.get(source_unit, ("", None))[0]
            if declared_unit in {"kg", "L"} and declared_unit != unit:
                quantity, unit, status = None, "", "unit_conflict"

    unit_price = ""
    if price is None:
        status = "invalid_price"
    elif currency not in {"TRY", "TL", "₺"}:
        status = "unsupported_currency"
    elif PROMOTION_DEAL.search(name) and not is_listing:
        status = "promotion_terms_unverified"
    elif quantity is not None:
        unit_price = format((price / quantity).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ), "f")
    return dict(zip(FIELDS, [
        format(quantity, "f") if quantity is not None else "",
        unit,
        unit_price,
        f"TL/{unit}" if unit_price else "",
        status,
        promotion,
    ]))


@lru_cache(maxsize=65536)
def name_key(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold().replace("ı", "i"))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.findall(r"\w+", text))


def code_key(value):
    text = str(value or "").strip()
    return text.lstrip("0") if text.isdecimal() else ""


def load_basket(path):
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    names, rooms, labels = {}, {}, {}
    try:
        sheet = "Basket" if "Basket" in workbook.sheetnames else "Sepet"
        rows = workbook[sheet].values
        aliases = {'Item ID': 'Ürün ID', 'Product / service': 'Ürün / hizmet', 'Description (brand, model, quantity)': 'Tanım (marka, model, miktar)', 'DB subcategory code': 'DB alt kategori kodu', 'DB example record 1': 'DB örnek kayıt 1', 'DB example record 2': 'DB örnek kayıt 2'}
        header = [aliases.get(cell, cell) for cell in next(rows)]
        for values in rows:
            entry = dict(zip(header, values))
            item = entry["Ürün ID"]
            if not item:
                continue
            labels[item] = entry["Ürün / hizmet"]
            category = code_key(entry["DB alt kategori kodu"])
            if labels[item] == "Kira":
                room = re.search(r"\d+\+\d+", entry["Tanım (marka, model, miktar)"] or "")
                if room:
                    rooms[category, room[0]] = item
                continue
            for column in ("DB örnek kayıt 1", "DB örnek kayıt 2"):
                key = name_key(entry[column])
                # The example rows can conflict with the basket definition.
                if item == "P022" and "ithal" not in key.split():
                    continue
                if item == "P025" and "fume" in key.split():
                    continue
                if item == "P116" and "kopru" not in key and "koprusu" not in key:
                    continue
                if item in {"P118", "P119"} and "ilk binis" not in key:
                    continue
                if item == "P121" and "3 5 km" not in key:
                    continue
                if key:
                    names.setdefault(key, set()).add((category, item))
            if item == "P022":
                names.setdefault("muz ithal kg", set()).add((category, item))
    finally:
        workbook.close()
    return names, rooms, labels


def basket_item(row, basket, is_listing):
    names, rooms, _ = basket
    category = code_key(row.get("sub_category_number"))
    if is_listing:
        return rooms.get((category, (row.get("Rooms") or "").strip()))
    candidates = names.get(name_key(row["product_name"]), set())
    matches = {item for code, item in candidates if not category or code == category}
    if len(matches) == 1:
        return next(iter(matches))
    return None


def source_columns(columns):
    keys = {name_key(column).replace("_", "").replace(" ", ""): column for column in columns}
    name = keys.get("productname") or (keys.get("name") if "saleprice" in keys else None)
    price = keys.get("price") or keys.get("pricetl") or keys.get("saleprice")
    if not name or not price:
        raise UnsupportedCSV("No supported product name and price columns.")
    return name, price


def transport_reader(first_row, first_line, source, filename):
    """Read route tables and passenger fares from the transport scrapers."""
    title = filename.casefold()
    if "product_name" in first_row and "price" in first_row:
        return None
    if title.startswith(("sehirhatlari_fares", "ido_fares")):
        first_key = name_key(first_row[0]) if first_row else ""
        if first_key == "merkez hatlar":
            header = next(csv.reader(source), [])
            if not header or name_key(header[0]) != "tam tl":
                raise UnsupportedCSV("Could not verify the full fare column in the ferry table.")
            lines = source
        else:
            if len(first_row) != 2 or parse_price(first_row[1]) is None:
                raise UnsupportedCSV("Could not verify the ferry fare format.")
            lines = chain([first_line], source)
        return csv.DictReader(lines, fieldnames=["product_name", "price"])
    if title.startswith(("minibus_prices", "taxi_prices", "tcdd_trains")):
        return csv.DictReader(chain([first_line], source))
    return None


def normalize_file(source_path, output_path, basket=None):
    counts = Counter()

    with source_path.open(encoding="utf-8-sig", newline="") as source:
        first_line = source.readline()
        first_row = next(csv.reader([first_line]), [])
        reader = transport_reader(first_row, first_line, source, source_path.name)
        route_fares = reader is not None
        # Some Kim files start immediately with product and explicit TL price.
        if reader is None and (len(first_row) == 2 and re.search(TL_MARKER, first_row[1].upper())
                and parse_price(first_row[1]) is not None):
            reader = csv.DictReader(chain([first_line], source), fieldnames=["product_name", "price"])
        elif reader is None:
            reader = csv.DictReader(chain([first_line], source))
        columns = reader.fieldnames or []
        if not any(column.strip() for column in columns):
            raise UnsupportedCSV("Empty CSV.")
        if route_fares and columns == ["Güzergah", "Ücret"]:
            name_column, price_column = columns
        elif route_fares and columns == ["Departure // Arrival", "MinimumPrice (TL)"]:
            name_column, price_column = columns
        elif {"bank", "transfer_type", "fee_tl"}.issubset(columns) or {
            "bank", "fee_type", "minimum_percentage"
        }.issubset(columns):
            raise UnsupportedCSV("The current basket mapping has no entry for bank transaction fees.")
        elif first_row and first_row[0] == "TTB İçerik Listesi":
            raise UnsupportedCSV("The TTB catalog uses tariff units in place of TRY prices.")
        else:
            name_column, price_column = source_columns(columns)
        extra_fields = FIELDS + (["basket_id", "basket_item"] if basket else [])
        if set(extra_fields) & set(columns):
            raise UnsupportedCSV("The CSV has already been normalized.")
        is_listing = "AreaM2" in columns
        if is_listing and "Currency" not in columns:
            raise ValueError("Property data requires a Currency column.")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output = output_path.open("x", encoding="utf-8-sig", newline="")
        try:
            with output:
                writer = csv.DictWriter(output, fieldnames=columns + extra_fields)
                writer.writeheader()
                for row in reader:
                    if None in row or None in row.values():
                        raise ValueError(f"Row {reader.line_num} has an incorrect column count.")
                    raw_row = row
                    if name_column != "product_name":
                        row = {**row, "product_name": row[name_column]}
                    adult_fare = False
                    if route_fares:
                        title = source_path.name.casefold()
                        name = name_key(row["product_name"])
                        if title.startswith("sehirhatlari_fares"):
                            adult_fare = bool(re.search(r"\w\s*[-–]\s*\w", row["product_name"]))
                        elif title.startswith("ido_fares"):
                            adult_fare = name == "yolcu tam"
                    item = None
                    if basket:
                        if route_fares and columns == ["product_name", "price"]:
                            if adult_fare and parse_price(row["price"]) is not None:
                                item = "P120"
                            if item not in basket[2] or basket[2][item] != "Deniz ulaşımı":
                                item = None
                        else:
                            item = basket_item(row, basket, is_listing)
                        if item is None:
                            counts["basket_unmatched"] += 1
                            continue
                    result = normalize(row, is_listing, price_column, item)
                    if adult_fare or (route_fares and name_column != "product_name" and not basket):
                        price = parse_price(row[price_column])
                        if price is not None:
                            unit = "sefer" if source_path.name.casefold().startswith("taxi_prices") else "biniş"
                            result.update(normalized_quantity="1", normalized_unit=unit,
                                          unit_price=format(price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f"),
                                          unit_price_unit=f"TL/{unit}",
                                          normalization_status="ok")
                    if basket:
                        result.update(basket_id=item, basket_item=basket[2][item])
                    writer.writerow({**raw_row, **result})
                    counts[result["normalization_status"]] += 1
        except (Exception, KeyboardInterrupt):
            output_path.unlink(missing_ok=True)
            raise
    return counts


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--basket", type=Path, help="Excel workbook containing the project basket")
    args = parser.parse_args()
    try:
        basket = load_basket(args.basket) if args.basket else None
    except (ImportError, OSError, ValueError, KeyError) as error:
        parser.error(f"Could not read the basket workbook: {error}")
    source = args.source.resolve()
    output = args.output.resolve()

    if source.is_dir():
        if output == source or source in output.parents:
            parser.error("Choose an output directory outside the source directory.")
        if output.exists() and not output.is_dir():
            parser.error("The output path must be a directory.")
        files = sorted(
            path for path in source.rglob("*")
            if path.suffix.lower() == ".csv" and path.is_file()
        )
        if not files:
            parser.error("The source directory contains no CSV files.")
        jobs = [(path, output / path.relative_to(source)) for path in files]
        if any(source in target.resolve().parents for _, target in jobs):
            parser.error("Output files must be outside the source directory.")
    elif source.is_file():
        jobs = [(source, output)]
    else:
        parser.error(f"Source not found: {args.source}")

    totals = Counter()
    failed = 0
    skipped = 0
    for input_path, output_path in jobs:
        label = input_path.relative_to(source) if source.is_dir() else input_path.name
        try:
            counts = normalize_file(input_path, output_path, basket)
        except UnsupportedCSV as error:
            skipped += 1
            print(f"{label}: skipped. {error}")
        except FileExistsError as error:
            if output_path.is_file():
                skipped += 1
                print(f"{label}: skipped because the output already exists.")
            else:
                failed += 1
                print(f"{label}: {error}", file=sys.stderr)
        except (OSError, ValueError, csv.Error, InvalidOperation) as error:
            failed += 1
            print(f"{label}: {error}", file=sys.stderr)
        else:
            totals.update(counts)
            written = sum(counts.values()) - counts["basket_unmatched"]
            print(f"{label}: {written} rows written. {dict(counts)}")

    if source.is_dir():
        processed = len(jobs) - failed - skipped
        print(f"Files: {processed} processed, {skipped} skipped, {failed} failed.")
        print(f"Total rows evaluated: {sum(totals.values())}. {dict(totals)}")
    return int(bool(failed or (skipped and source.is_file())))


if __name__ == "__main__":
    raise SystemExit(main())
