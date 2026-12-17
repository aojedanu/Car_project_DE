import csv
import os
import re
import sys
import unicodedata
from collections import Counter, OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import psycopg
from psycopg.rows import dict_row

DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
EXCEL_EPOCH = date(1899, 12, 30)

def clean_text(value):
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    s = str(value).strip()
    if not s or s.lower() in {"nan", "none", "null", "n/a", "na"}:
        return None
    return s

def clean_code(value):
    # Like clean_text, but keeps short codes that read as NA text: the
    # province code "NA" (Navarra) is a real value, not missing data.
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    s = str(value).strip()
    if not s or s.lower() in {"nan", "none", "null", "n/a"}:
        return None
    return s

def norm(value):
    s = clean_text(value)
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]+", "", s.upper())

def number(value):
    s = clean_text(value)
    if not s:
        return None
    s = s.replace(",", ".")
    matches = re.findall(r"-?\d+(?:\.\d+)?", s)
    if not matches:
        return None
    try:
        return float(matches[0])
    except ValueError:
        return None

def integer(value):
    n = number(value)
    return int(round(n)) if n is not None else None

def parse_date(value):
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = clean_text(value)
    if not s:
        return None
    # DGT exports store dates as Excel serial numbers (e.g. 45659.0 = 2025-01-31).
    if re.fullmatch(r"\d{5}(?:\.0+)?", s):
        return EXCEL_EPOCH + timedelta(days=int(float(s)))
    try:
        dt = pd.to_datetime(value, dayfirst=True, errors="coerce")
        return None if pd.isna(dt) else dt.date()
    except Exception:
        return None

def clean_level(value):
    # The source contains Excel formula errors (#ERROR!, #NAME?, ...) and
    # cached 0s from unevaluated "=6EA"-style formulas where the emissions
    # level is unknown; store NULL instead, or the real code after "=".
    s = clean_text(value)
    if not s:
        return None
    s = s.lstrip("=").strip()
    if not s or s in {"0", "0.0"}:
        return None
    if re.fullmatch(r"#[A-Z]+[!?]", s):
        return None
    return s

def read_dataset(path):
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        df = pd.read_excel(path, dtype=object, keep_default_na=False)
    elif suffix in {".csv", ".txt"}:
        try:
            df = pd.read_csv(path, dtype=object, sep=None, engine="python", encoding="utf-8-sig", keep_default_na=False)
        except UnicodeDecodeError:
            df = pd.read_csv(path, dtype=object, sep=None, engine="python", encoding="latin-1", keep_default_na=False)
    else:
        raise ValueError(f"Formato no soportado: {path}")
    df.columns = [str(c).strip() for c in df.columns]
    return df

def find_file(explicit, patterns, description):
    if explicit:
        p = DATA_DIR / explicit
        if not p.exists():
            raise FileNotFoundError(f"{description}: no existe {p}")
        return p
    candidates = [p for p in DATA_DIR.iterdir()
                  if p.is_file() and p.suffix.lower() in {".csv", ".xlsx", ".xls"}]
    for pattern in patterns:
        matches = [p for p in candidates if pattern in norm(p.stem)]
        if matches:
            return sorted(matches)[0]
    return None

GLOB_CHARS = "*?["

def find_regs_files(explicit, patterns, description, exclude=None):
    # A glob pattern may select several registrations files, processed in
    # sorted (month) order; a plain name keeps the single-file behaviour.
    spec = (explicit or "").strip()
    if spec and any(ch in spec for ch in GLOB_CHARS):
        matches = [p for p in sorted(DATA_DIR.glob(spec))
                   if p.is_file() and p.suffix.lower() in {".csv", ".xlsx", ".xls"}
                   and p != exclude]
        if not matches:
            raise FileNotFoundError(
                f"{description}: the pattern '{spec}' does not match any files in {DATA_DIR}")
        best = {}
        for p in matches:
            stem = p.stem
            base = stem[:-len("_valoradas")] if stem.endswith("_valoradas") else stem
            current = best.get(base)
            if current is None or (p.stem.endswith("_valoradas")
                                   and not current.stem.endswith("_valoradas")):
                best[base] = p
        return sorted(best.values())
    path = find_file(spec or None, patterns, description)
    if not path:
        return None
    return [path]

def indexed(row):
    # Column lookup insensitive to case, spacing and accents, built once per row.
    return {norm(k): v for k, v in row.items()}

def get(indexed_row, *names):
    for name in names:
        v = indexed_row.get(norm(name))
        if v is None:
            continue
        if isinstance(v, float) and pd.isna(v):
            continue
        if isinstance(v, str) and not v.strip():
            continue
        return v
    return None

# Normalized brand -> country of origin for dw.vehicles.country.
# Source: etl/brand_countries.csv (brand,country — one row per brand).
def load_brand_countries():
    path = Path(__file__).resolve().with_name("brand_countries.csv")
    mapping = {}
    if not path.is_file():
        print(f"Warning: file not found {path.name}; dw.vehicles.country will be empty.", file=sys.stderr)
        return mapping
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.reader(fh):
            if not row or len(row) < 2:
                continue
            brand, country = row[0].strip(), row[1].strip()
            if not brand or brand.lower() == "brand":
                continue
            if country:
                mapping[norm(brand)] = country
    return mapping

BRAND_COUNTRY = load_brand_countries()

# Canonical English fuel labels. Keys are norm() forms so accents, case and
# punctuation collapse ("Diésel" == "Diesel", "Petrol/Diesel" == "Petrol, Diesel").
# Unknown values pass through unchanged.
FUEL_EN = {
    # Spanish DGT categories
    "GASOLINA": "Petrol",
    "DIESEL": "Diesel",
    "ELECTRICO": "Electric",
    "HIBRIDOGASOLINAELECTRICO": "Hybrid Petrol-Electric",
    "HIBRIDODIESELELECTRICO": "Hybrid Diesel-Electric",
    "GASOLINAGLPOETANOLGASOLINA": "LPG/Ethanol Petrol",
    "HIDROGENO": "Hydrogen",
    # Catalogue English variants
    "PETROL": "Petrol",
    "GAS": "Petrol",
    "PETROLAWD": "Petrol",
    "ELECTRIC": "Electric",
    "HYBRID": "Hybrid Petrol-Electric",
    "HYBRIDPETROL": "Hybrid Petrol-Electric",
    "PETROLHYBRID": "Hybrid Petrol-Electric",
    "HYBRIDGASELECTRIC": "Hybrid Petrol-Electric",
    "HYBRIDELECTRIC": "Hybrid Petrol-Electric",
    "PETROLEV": "Hybrid Petrol-Electric",
    "PLUGINHYBRID": "Hybrid Petrol-Electric",
    "HYBRIDPLUGIN": "Hybrid Petrol-Electric",
    "PLUGINHYRBRID": "Hybrid Petrol-Electric",
    "GASHYBRID": "Hybrid Petrol-Electric",
    "DIESELHYBRID": "Hybrid Diesel-Electric",
    "PETROLDIESEL": "Hybrid Diesel-Electric",
    "DIESELPETROL": "Hybrid Diesel-Electric",
    "HYDROGEN": "Hydrogen",
    "CNGPETROL": "LPG/Ethanol Petrol",
}

def normalize_fuel(value):
    s = clean_text(value)
    if not s:
        return None
    return FUEL_EN.get(norm(s), s)

def catalog_car(row):
    idx = indexed(row)
    brand = clean_text(get(idx, "Company Names", "brand", "MARCA", "MARCA_ITV"))
    name = clean_text(get(idx, "Cars Names", "name", "model", "MODELO_ITV"))
    if not brand or not name:
        return None
    cc = number(get(idx, "CC/Battery Capacity", "CILINDRADA_ITV", "battery_capacity"))
    return {
        "brand": brand.upper(), "name": name.upper(),
        "type": clean_text(get(idx, "type", "Carroceria", "CARROCERIA")),
        "weight": number(get(idx, "weight", "TARA", "MASA_ORDEN_MARCHA_ITV")),
        "seats": integer(get(idx, "Seats", "NUM_PLAZAS", "NUM_PLAZAS_MAX")),
        "engine": clean_text(get(idx, "Engines", "engine", "MOTOR")),
        "battery_capacity": cc,
        "horse_power": integer(get(idx, "HorsePower", "horse_power", "hourse_power")),
        "fuel_type": normalize_fuel(get(idx, "Fuel Types", "fuel_type", "TIPO_ALIMENTACION_ITV")),
        "wh_km_intake": None,
        "country": None,
    }

def resolve_key(key, csv_keys, csv_by_brand):
    # Map a DGT (brand, model) onto the catalogue key when possible:
    # exact match first, then brand/model containment ("MERCEDESBENZ" ~ "MERCEDES",
    # "GOLF16TDI" contains "GOLF").
    # Candidates are collected and sorted (longest model name, then lexicographic)
    # so the result never depends on set iteration order: reloads must be stable.
    if key in csv_keys:
        return key
    b, n = key
    matches = []
    for cb in csv_by_brand:
        if cb == b or (len(cb) >= 4 and (cb in b or b in cb)):
            for cn in csv_by_brand[cb]:
                if cn in n or n in cn:
                    matches.append((cb, cn))
    if not matches:
        return key
    matches.sort(key=lambda t: (-len(t[1]), t[1], t[0]))
    return matches[0]

def conn():
    return psycopg.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "car_dw"),
        user=os.getenv("DB_USER", "car_user"),
        password=os.getenv("DB_PASSWORD"),
        row_factory=dict_row
    )

def upsert_vehicle(cur, rec):
    cur.execute("""
        INSERT INTO dw.vehicles
          (brand,name,type,weight,seats,engine,battery_capacity,
           horse_power,fuel_type,country,wh_km_intake)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (brand,name) DO UPDATE SET
          type=COALESCE(dw.vehicles.type,EXCLUDED.type),
          weight=COALESCE(dw.vehicles.weight,EXCLUDED.weight),
          seats=COALESCE(dw.vehicles.seats,EXCLUDED.seats),
          engine=COALESCE(dw.vehicles.engine,EXCLUDED.engine),
          battery_capacity=COALESCE(dw.vehicles.battery_capacity,EXCLUDED.battery_capacity),
          horse_power=COALESCE(dw.vehicles.horse_power,EXCLUDED.horse_power),
          fuel_type=COALESCE(dw.vehicles.fuel_type,EXCLUDED.fuel_type),
          country=COALESCE(dw.vehicles.country,EXCLUDED.country),
          wh_km_intake=COALESCE(dw.vehicles.wh_km_intake,EXCLUDED.wh_km_intake)
        RETURNING vehicle_id
    """, (rec["brand"], rec["name"], rec.get("type"), rec.get("weight"),
          rec.get("seats"), rec.get("engine"), rec.get("battery_capacity"),
          rec.get("horse_power"), rec.get("fuel_type"),
          rec.get("country"), rec.get("wh_km_intake")))
    return cur.fetchone()["vehicle_id"]

def upsert_location(cur, loc):
    locality, municipality, province, municipality_code, zip_code = loc
    cur.execute("""
      INSERT INTO dw.locations
        (locality,municipality,province_code,municipality_code,zip_code)
      VALUES (%s,%s,%s,%s,%s)
      ON CONFLICT (locality,municipality,province_code,municipality_code,zip_code)
      DO UPDATE SET locality=EXCLUDED.locality
      RETURNING location_id
    """, (locality, municipality, province, municipality_code, zip_code))
    return cur.fetchone()["location_id"]

def upsert_environment(cur, level):
    cur.execute("""
      INSERT INTO dw.environmental_specifications (emissions_level)
      VALUES (%s)
      ON CONFLICT (emissions_level)
      DO UPDATE SET emissions_level=EXCLUDED.emissions_level
      RETURNING environmentalspec_id
    """, (level,))
    return cur.fetchone()["environmentalspec_id"]

def upsert_date(cur, d):
    cur.execute("""
      INSERT INTO dw.dates (date_id,registration_date,day_of_week,month,day)
      VALUES (%s,%s,%s,%s,%s)
      ON CONFLICT (date_id) DO NOTHING
    """, (d, d, d.strftime("%A"), d.month, d.day))
    return d

def upsert_fact(cur, vehicle_id, location_id, env_id, d, seq, co2, boe_price):
    cur.execute("""
      INSERT INTO dw.registrations
        (vehicles_id,locations_id,environmental_specifications_id,
         dates_id,registration_number,co2_emissions,boe_price)
      VALUES (%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT (dates_id,locations_id,vehicles_id,registration_number)
      DO UPDATE SET
        environmental_specifications_id=EXCLUDED.environmental_specifications_id,
        co2_emissions=EXCLUDED.co2_emissions,
        boe_price=EXCLUDED.boe_price
    """, (vehicle_id, location_id, env_id, d, seq, co2, boe_price))

def column(df, *names):
    for nm in names:
        if nm in df.columns:
            return df[nm].tolist()
    return [None] * len(df)

def accumulate_dgt(reg_df, dgt):
    # Fold one registrations file into the shared DGT aggregation.
    n = len(reg_df)
    marca = column(reg_df, "MARCA_ITV", "MARCA_VEHICULO_BASE", "FABRICANTE_ITV")
    modelo = column(reg_df, "MODELO_ITV", "MODELO", "VERSION_ITV", "VARIANTE_ITV")
    carroceria = column(reg_df, "CARROCERIA", "COD_TIPO")
    masa = column(reg_df, "MASA_ORDEN_MARCHA_ITV", "TARA")
    plazas = column(reg_df, "NUM_PLAZAS", "NUM_PLAZAS_MAX")
    cilindrada = column(reg_df, "CILINDRADA_ITV")
    kw = column(reg_df, "KW_ITV")
    potencia = column(reg_df, "POTENCIA_ITV")
    combustible = column(reg_df, "TIPO_COMBUSTIBLE", "TIPO_ALIMENTACION_ITV")
    wh = column(reg_df, "CONSUMO_WH_KM_ITV")

    for i in range(n):
        brand = clean_text(marca[i])
        name = clean_text(modelo[i])
        if not brand or not name:
            continue
        key = (norm(brand), norm(name))
        agg = dgt.get(key)
        if agg is None:
            agg = {"brand": brand.upper(), "name": name.upper(), "type": None,
                   "weight": None, "seats": None, "cc": None, "hp": None,
                   "fuel": Counter(), "wh_sum": 0.0, "wh_n": 0}
            dgt[key] = agg
        if agg["type"] is None:
            agg["type"] = clean_text(carroceria[i])
        if agg["weight"] is None:
            agg["weight"] = number(masa[i])
        if agg["seats"] is None:
            agg["seats"] = integer(plazas[i])
        if agg["cc"] is None:
            agg["cc"] = number(cilindrada[i])
        if agg["hp"] is None:
            k = integer(kw[i])
            agg["hp"] = int(round(k * 1.341)) if k else integer(potencia[i])
        fuel = normalize_fuel(combustible[i])
        if fuel:
            agg["fuel"][fuel] += 1
        w = number(wh[i])
        if w and w > 0:
            agg["wh_sum"] += w
            agg["wh_n"] += 1

def finalize_vehicles(catalog_by_key, dgt):
    # Merge the catalogue with the accumulated DGT data and derive fields.
    csv_keys = set(catalog_by_key)
    csv_by_brand = {}
    for key in csv_keys:
        csv_by_brand.setdefault(key[0], set()).add(key[1])

    final = OrderedDict()
    for key, rec in catalog_by_key.items():
        final[key] = dict(rec)

    matched = 0
    for key, agg in dgt.items():
        target = resolve_key(key, csv_keys, csv_by_brand)
        if target in final:
            matched += 1
            rec = final[target]
            if rec.get("type") is None:
                rec["type"] = agg["type"]
            if rec.get("weight") is None:
                rec["weight"] = agg["weight"]
            if rec.get("seats") is None:
                rec["seats"] = agg["seats"]
            if rec.get("battery_capacity") is None:
                rec["battery_capacity"] = agg["cc"]
            if rec.get("horse_power") is None:
                rec["horse_power"] = agg["hp"]
            if agg["fuel"]:
                rec["fuel_type"] = agg["fuel"].most_common(1)[0][0]
            if agg["wh_n"]:
                rec["_wh_sum"] = rec.get("_wh_sum", 0.0) + agg["wh_sum"]
                rec["_wh_n"] = rec.get("_wh_n", 0) + agg["wh_n"]
        else:
            final[key] = {
                "brand": agg["brand"], "name": agg["name"],
                "type": agg["type"], "weight": agg["weight"],
                "seats": agg["seats"], "engine": None,
                "battery_capacity": agg["cc"], "horse_power": agg["hp"],
                "fuel_type": agg["fuel"].most_common(1)[0][0] if agg["fuel"] else None,
                "wh_km_intake": None, "country": None,
                "_wh_sum": agg["wh_sum"], "_wh_n": agg["wh_n"],
            }

    for rec in final.values():
        if rec.get("_wh_n"):
            rec["wh_km_intake"] = round(rec["_wh_sum"] / rec["_wh_n"], 2)
        else:
            rec.setdefault("wh_km_intake", None)
        rec["country"] = BRAND_COUNTRY.get(norm(rec["brand"]))

    return final, matched

def build_fact(reg_df, catalog_by_key, seq_by_group=None):
    n = len(reg_df)
    marca = column(reg_df, "MARCA_ITV", "MARCA_VEHICULO_BASE", "FABRICANTE_ITV")
    modelo = column(reg_df, "MODELO_ITV", "MODELO", "VERSION_ITV", "VARIANTE_ITV")
    localidad = column(reg_df, "LOCALIDAD_VEHICULO", "locality")
    municipio = column(reg_df, "MUNICIPIO", "municipality")
    provincia = column(reg_df, "COD_PROVINCIA_VEH", "COD_PROVINCIA_MAT", "province_code")
    cod_mun = column(reg_df, "COD_MUNICIPIO_INE_VEH", "municipality_code")
    cp = column(reg_df, "CODIGO_POSTAL", "zip_code")
    nivel = column(reg_df, "NIVEL_EMISIONES_EURO_ITV", "emissions_level")
    fecha = column(reg_df, "FEC_MATRICULA", "FEC_TRAMITE", "FEC_TRAMITACION", "registration_date")
    valor = column(reg_df, "VALOR_FISCAL")
    co2 = column(reg_df, "CO2_ITV", "co2_emissions")

    csv_keys = set(catalog_by_key)
    csv_by_brand = {}
    for key in csv_keys:
        csv_by_brand.setdefault(key[0], set()).add(key[1])

    skipped = 0
    boe_rows = 0
    co2_rows = 0
    rows = []
    if seq_by_group is None:
        seq_by_group = {}
    for i in range(n):
        brand = clean_text(marca[i])
        name = clean_text(modelo[i])
        d = parse_date(fecha[i])
        if not brand or not name or not d:
            skipped += 1
            continue
        key = resolve_key((norm(brand), norm(name)), csv_keys, csv_by_brand)
        loc = (clean_text(localidad[i]), clean_text(municipio[i]),
               clean_code(provincia[i]), integer(cod_mun[i]),
               integer(cp[i]) or None)
        level = clean_level(nivel[i])
        boe_price = number(valor[i])
        if boe_price is not None:
            boe_rows += 1
        emissions = number(co2[i])
        if emissions is not None:
            co2_rows += 1
        # One row per registered vehicle. registration_number is a sequence
        # (1..n) among the rows sharing the same model, date and location,
        # in source-file order; it is not a licence plate.
        group = (key, loc, d)
        seq = seq_by_group.get(group, 0) + 1
        seq_by_group[group] = seq
        rows.append((key, loc, level, d, seq, emissions, boe_price))

    return rows, skipped, boe_rows, co2_rows

def run():
    cars_path = find_file(os.getenv("CARS_FILE"), ["CARDATA", "CARSDATA", "CARS", "VEHICLE"], "Dataset de coches")
    regs_paths = find_regs_files(os.getenv("REGISTRATIONS_FILE"),
                                 ["MATRIC", "REGISTRATION", "DGT"],
                                 "Registrations dataset", exclude=cars_path)
    if not regs_paths:
        all_files = [p for p in DATA_DIR.iterdir() if p.is_file() and p.suffix.lower() in {".csv",".xlsx",".xls"}]
        remaining = [p for p in all_files if p != cars_path]
        if len(remaining) == 1:
            regs_paths = [remaining[0]]
        elif len(all_files) == 1:
            regs_paths = [all_files[0]]
    if not regs_paths:
        raise FileNotFoundError("The dataset of registrations is missing; please provide a file matching the pattern ")
    if len(regs_paths) == 1:
        print(f"Registrations: {regs_paths[0]}")
    else:
        print(f"Registrations: {len(regs_paths)} files: "
              f"{', '.join(p.name for p in regs_paths)}")

    catalog_by_key = {}
    if cars_path:
        print(f"Car catalog: {cars_path}")
        car_df = read_dataset(cars_path)
        for _, r in car_df.iterrows():
            car = catalog_car(r.to_dict())
            if car:
                catalog_by_key[(norm(car["brand"]), norm(car["name"]))] = car
    else:
        print("No separate catalog found; only the registrations dataset will be integrated.")

    dgt = {}
    rows = []
    seq_by_group = {}
    skipped = 0
    boe_rows = 0
    co2_rows = 0
    total_read = 0
    for path in regs_paths:
        reg_df = read_dataset(path)
        total_read += len(reg_df)
        accumulate_dgt(reg_df, dgt)
        file_rows, file_skipped, file_boe, file_co2 = build_fact(reg_df, catalog_by_key, seq_by_group)
        rows.extend(file_rows)
        skipped += file_skipped
        boe_rows += file_boe
        co2_rows += file_co2
        del reg_df

    vehicles, matched = finalize_vehicles(catalog_by_key, dgt)

    print(f"Models: catalog={len(catalog_by_key)} dgt={len(dgt)} "
          f"total_dim={len(vehicles)} dgt_matched_with_catalog={matched}")
    if dgt:
        print(f"Match catalog-DGT: {100 * matched / len(dgt):.1f}% of the DGT models")
    print(f"Rows: read={total_read} skipped={skipped} "
          f"registrations={len(rows)}")
    total_rows = total_read - skipped
    if total_rows:
        print(f"Coverage: boe_price={100 * boe_rows / total_rows:.1f}% "
              f"co2={100 * co2_rows / total_rows:.1f}%")

    with conn() as connection:
        with connection.cursor() as cur:
            vehicle_ids = {key: upsert_vehicle(cur, rec)
                           for key, rec in vehicles.items()}
            loc_ids = OrderedDict()
            for _, loc, _, _, _, _, _ in rows:
                if loc not in loc_ids:
                    loc_ids[loc] = upsert_location(cur, loc)
            env_ids = OrderedDict()
            for _, _, level, _, _, _, _ in rows:
                if level not in env_ids:
                    env_ids[level] = upsert_environment(cur, level)
            dates_seen = set()
            for _, _, _, d, _, _, _ in rows:
                if d not in dates_seen:
                    dates_seen.add(d)
                    upsert_date(cur, d)
            for vkey, loc, level, d, seq, emissions, boe_price in rows:
                upsert_fact(cur, vehicle_ids[vkey], loc_ids[loc],
                            env_ids[level], d, seq, emissions, boe_price)
        connection.commit()

    print(f"ETL completed. Records loaded: {len(rows)}; "
          f"vehicles: {len(vehicle_ids)}; locations: {len(loc_ids)}; "
          f"dates: {len(dates_seen)}")

if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"ERROR ETL: {exc}", file=sys.stderr)
        raise
