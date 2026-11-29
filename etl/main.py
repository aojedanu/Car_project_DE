import csv
import os
import re
import sys
import unicodedata
from pathlib import Path
from datetime import datetime, date

import pandas as pd
import psycopg
from psycopg.rows import dict_row

DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))

def clean_text(value):
    if value is None or pd.isna(value):
        return None
    s = str(value).strip()
    if not s or s.lower() in {"nan", "none", "null", "n/a", "na"}:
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
    # Keep numeric portion; supports "3,982 cc", "630 hp", "70-85 hp".
    matches = re.findall(r"-?\d+(?:\.\d+)?", s)
    if not matches:
        return None
    try:
        return float(matches[0])
    except ValueError:
        return None

def price_number(value):
    # Catalog prices use "," as thousands separator ("$1,100,000") and may be
    # ranges ("$12,000-$15,000"): strip separators and average the range.
    s = clean_text(value)
    if not s:
        return None
    nums = [float(m.replace(",", "")) for m in re.findall(r"\d[\d,]*(?:\.\d+)?", s)]
    return sum(nums) / len(nums) if nums else None

def integer(value):
    n = number(value)
    return int(round(n)) if n is not None else None

def parse_date(value):
    s = clean_text(value)
    if not s:
        return None
    # DGT files commonly use dd/mm/yyyy; pandas also handles Excel date cells.
    try:
        dt = pd.to_datetime(value, dayfirst=True, errors="coerce")
        return None if pd.isna(dt) else dt.date()
    except Exception:
        return None

def read_dataset(path):
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        df = pd.read_excel(path, dtype=object)
    elif suffix in {".csv", ".txt"}:
        try:
            df = pd.read_csv(path, dtype=object, sep=None, engine="python", encoding="utf-8-sig")
        except UnicodeDecodeError:
            df = pd.read_csv(path, dtype=object, sep=None, engine="python", encoding="latin-1")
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

def first(row, *names):
    # Match column names case/spacing/accents-insensitively.
    indexed = {norm(k): v for k, v in row.items()}
    for name in names:
        key = norm(name)
        if key in indexed:
            return indexed[key]
    return None

def catalog_car(row):
    brand = clean_text(first(row, "Company Names", "brand", "MARCA", "MARCA_ITV"))
    name = clean_text(first(row, "Cars Names", "name", "model", "MODELO_ITV"))
    if not brand or not name:
        return None
    engine = clean_text(first(row, "Engines", "engine", "MOTOR"))
    cc = number(first(row, "CC/Battery Capacity", "CILINDRADA_ITV", "battery_capacity"))
    hp = integer(first(row, "HorsePower", "hourse_power", "horse_power"))
    seats = integer(first(row, "Seats", "NUM_PLAZAS", "NUM_PLAZAS_MAX"))
    fuel = clean_text(first(row, "Fuel Types", "fuel_type", "TIPO_ALIMENTACION_ITV"))
    price = price_number(first(row, "Cars Prices", "price", "mean_price"))
    return {
        "brand": brand.upper(), "name": name.upper(),
        "type": clean_text(first(row, "type", "Carroceria", "CARROCERIA")),
        "weight": number(first(row, "weight", "TARA", "MASA_ORDEN_MARCHA_ITV")),
        "seats": seats, "engine": engine,
        "battery_capacity": cc if (fuel and any(x in norm(fuel) for x in ["ELECTRIC", "HYBRID", "PLUGIN"])) else None,
        "hourse_power": hp, "fuel_type": fuel, "price": price,
        "cc": cc
    }

def registration_car(row):
    brand = clean_text(first(row, "MARCA_ITV", "MARCA_VEHICULO_BASE", "FABRICANTE_ITV"))
    name = clean_text(first(row, "MODELO_ITV", "MODELO", "VERSION_ITV"))
    if not brand:
        brand = clean_text(first(row, "FABRICANTE_ITV"))
    if not name:
        name = clean_text(first(row, "VERSION_ITV", "VARIANTE_ITV"))
    if not brand or not name:
        return None
    fuel_code = clean_text(first(row, "CATEGORIA_VEHICULO_ELECTRICO", "TIPO_ALIMENTACION_ITV", "COD_PROPULSION_ITV"))
    return {
        "brand": brand.upper(), "name": name.upper(),
        "type": clean_text(first(row, "CARROCERIA", "COD_TIPO")),
        "weight": number(first(row, "MASA_ORDEN_MARCHA_ITV", "TARA")),
        "seats": integer(first(row, "NUM_PLAZAS", "NUM_PLAZAS_MAX")),
        "engine": clean_text(first(row, "CILINDRADA_ITV")),
        "battery_capacity": number(first(row, "AUTONOMIA_VEHICULO_ELECTRICO")),
        "hourse_power": integer(first(row, "KW_ITV")) * 1.341 if integer(first(row, "KW_ITV")) else integer(first(row, "POTENCIA_ITV")),
        "fuel_type": fuel_code, "price": None,
        "cc": number(first(row, "CILINDRADA_ITV"))
    }

def conn():
    return psycopg.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "car_dw"),
        user=os.getenv("DB_USER", "car_user"),
        password=os.getenv("DB_PASSWORD"),
        row_factory=dict_row
    )

def upsert_vehicle(cur, car, catalog_by_key):
    key = (norm(car["brand"]), norm(car["name"]))
    catalog = catalog_by_key.get(key)
    # Catalog provides richer specs/price; DGT values fill missing values.
    if catalog:
        merged = dict(car)
        for k in ["type", "weight", "seats", "engine", "battery_capacity", "hourse_power", "fuel_type", "cc"]:
            if merged.get(k) is None:
                merged[k] = catalog.get(k)
        price = catalog.get("price")
    else:
        merged, price = car, None
    if price is None:
        price = car.get("price")

    cur.execute("""
        INSERT INTO dw.vehicles
          (brand,name,type,weight,seats,engine,battery_capacity,hourse_power,fuel_type,mean_price)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (brand,name) DO UPDATE SET
          type=COALESCE(dw.vehicles.type,EXCLUDED.type),
          weight=COALESCE(dw.vehicles.weight,EXCLUDED.weight),
          seats=COALESCE(dw.vehicles.seats,EXCLUDED.seats),
          engine=COALESCE(dw.vehicles.engine,EXCLUDED.engine),
          battery_capacity=COALESCE(dw.vehicles.battery_capacity,EXCLUDED.battery_capacity),
          hourse_power=COALESCE(dw.vehicles.hourse_power,EXCLUDED.hourse_power),
          fuel_type=COALESCE(dw.vehicles.fuel_type,EXCLUDED.fuel_type),
          mean_price=COALESCE(dw.vehicles.mean_price,EXCLUDED.mean_price)
        RETURNING vehicle_id
    """, (merged["brand"], merged["name"], merged.get("type"), merged.get("weight"),
          merged.get("seats"), merged.get("engine"), merged.get("battery_capacity"),
          integer(merged.get("hourse_power")), merged.get("fuel_type"), price))
    return cur.fetchone()["vehicle_id"]

def get_location(cur, row):
    locality = clean_text(first(row, "LOCALIDAD_VEHICULO", "locality"))
    municipality = clean_text(first(row, "MUNICIPIO", "municipality"))
    province = clean_text(first(row, "COD_PROVINCIA_VEH", "COD_PROVINCIA_MAT", "province_code"))
    municipality_code = integer(first(row, "COD_MUNICIPIO_INE_VEH", "municipality_code"))
    zip_code = integer(first(row, "CODIGO_POSTAL", "zip_code"))
    cur.execute("""
      INSERT INTO dw.locations
        (locality,municipality,province_code,municipality_code,zip_code)
      VALUES (%s,%s,%s,%s,%s)
      ON CONFLICT (locality,municipality,province_code,municipality_code,zip_code)
      DO UPDATE SET locality=EXCLUDED.locality
      RETURNING location_id
    """, (locality, municipality, province, municipality_code, zip_code))
    return cur.fetchone()["location_id"]

def get_environment(cur, row):
    co2 = integer(first(row, "CO2_ITV", "co2_emissions"))
    level = clean_text(first(row, "NIVEL_EMISIONES_EURO_ITV", "emissions_level"))
    wh = integer(first(row, "CONSUMO_WH_KM_ITV", "wh_km_intake"))
    cur.execute("""
      INSERT INTO dw.environmental_specifications
        (co2_emissions,emissions_level,wh_km_intake)
      VALUES (%s,%s,%s)
      ON CONFLICT (co2_emissions,emissions_level,wh_km_intake)
      DO UPDATE SET co2_emissions=EXCLUDED.co2_emissions
      RETURNING environmentalspec_id
    """, (co2, level, wh))
    return cur.fetchone()["environmentalspec_id"]

def get_date(cur, d):
    cur.execute("""
      INSERT INTO dw.dates (date_id,registration_date,day_of_week,month,day)
      VALUES (%s,%s,%s,%s,%s)
      ON CONFLICT (date_id) DO NOTHING
    """, (d, d, d.strftime("%A"), d.month, d.day))
    return d

def run():
    cars_path = find_file(os.getenv("CARS_FILE"), ["CARDATA", "CARSDATA", "CARS", "VEHICLE"], "Dataset de coches")
    regs_path = find_file(os.getenv("REGISTRATIONS_FILE"), ["MATRIC", "REGISTRATION", "DGT"], "Dataset de matriculaciones")
    if not regs_path:
        # If there are exactly two datasets and one is the catalog,
        # treat the other file as the registrations source.
        all_files = [p for p in DATA_DIR.iterdir() if p.is_file() and p.suffix.lower() in {".csv",".xlsx",".xls"}]
        remaining = [p for p in all_files if p != cars_path]
        if len(remaining) == 1:
            regs_path = remaining[0]
        elif len(all_files) == 1:
            regs_path = all_files[0]
    if not regs_path:
        raise FileNotFoundError("No detecto el dataset de matriculaciones. Define REGISTRATIONS_FILE en .env.")
    print(f"Matriculaciones: {regs_path}")
    reg_df = read_dataset(regs_path)
    catalog_by_key = {}
    if cars_path and cars_path != regs_path:
        print(f"Catálogo coches: {cars_path}")
        car_df = read_dataset(cars_path)
        for _, r in car_df.iterrows():
            car = catalog_car(r.to_dict())
            if car:
                catalog_by_key[(norm(car["brand"]), norm(car["name"]))] = car
    else:
        print("No se encontró catálogo separado; se integrará solo el dataset de matriculaciones.")

    count = 0
    with conn() as connection:
        with connection.cursor() as cur:
            # Load catalog records first so catalog-only vehicles also exist.
            for car in catalog_by_key.values():
                upsert_vehicle(cur, car, {})
            for _, r in reg_df.iterrows():
                row = r.to_dict()
                car = registration_car(row)
                d = parse_date(first(row, "FEC_MATRICULA", "FEC_TRAMITE", "FEC_TRAMITACION", "registration_date"))
                if not car or not d:
                    continue
                vehicle_id = upsert_vehicle(cur, car, catalog_by_key)
                location_id = get_location(cur, row)
                env_id = get_environment(cur, row)
                date_id = get_date(cur, d)
                cur.execute("""
                  INSERT INTO dw.registrations
                    (vehicles_id,locations_id,environmental_specifications_id,
                     dates_id,registration_number)
                  VALUES (%s,%s,%s,%s,1)
                  ON CONFLICT (vehicles_id,locations_id,
                               environmental_specifications_id,dates_id)
                  DO UPDATE SET
                    registration_number=dw.registrations.registration_number+1
                """, (vehicle_id, location_id, env_id, date_id))
                count += 1
        connection.commit()
    print(f"ETL terminado. Filas de matriculación procesadas: {count}")

if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"ERROR ETL: {exc}", file=sys.stderr)
        raise
