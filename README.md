# Car_project_DE

Data warehouse with a star schema for car matriculation in Spain during 2025, loaded from the DGT registration dataset and an open car catalogue.

This snapshot is fully reproducible: it contains the source code (`docker-compose.yml`, `Dockerfile`), the DDL script, the ETL pipeline and the raw datasets of the delivery package. With Docker installed you can go from a fresh copy to a populated database in a few commands.

## Repository layout

```
Car_project_DE/
├── docker-compose.yml       # Services: postgres + etl + data_quality + reverse_etl (profile "etl")
├── Dockerfile               # Python 3.12 image that runs the ETL
├── requirements.txt         # pandas, openpyxl, psycopg
├── .env                     # Local configuration (create it, see below; ignored by Git)
├── sql/
│   └── 00_schema.sql        # DDL: creates schema `dw` and all tables
├── etl/
│   ├── main.py              # ETL/ELT pipeline (reads data, inserts into dw.*)
│   ├── reverse_etl.py       # Derives dw.registrations.buyer_profile (runs after the tests)
│   └── brand_countries.csv  # Brand → country mapping for dw.vehicles.country
├── Test/
│   └── quality_chacks.py    # 24 SQL assertions → dw.data_quality_logs
└── data/                    # Datasets are copied here (ignored by Git)
    ├── CarsDatasets2025.csv                      # Car catalogue
    ├── matriculaciones_2025XX.xlsx               # Raw DGT registrations, one file per month (reference)
    └── matriculaciones_2025XX_valoradas.xlsx      # DGT registrations with VALOR_FISCAL and TIPO_COMBUSTIBLE (ETL input)
```

## Prerequisites

- Docker with Compose v2 (Docker Desktop or Docker Engine with the compose plugin).
- pgAdmin 4 or any other SQL client to inspect the database.
- No Python installation required on the host: the ETL runs inside its container.

## Configuration

Create a file named `.env` in the repository root with the following content (set your own password):

```env
POSTGRES_DB=car_dw
POSTGRES_USER=car_user
POSTGRES_PASSWORD=change_me
POSTGRES_PORT=5432
REGISTRATIONS_FILE=matriculaciones_202501_valoradas.xlsx
CARS_FILE=CarsDatasets2025.csv
```

| Variable | Default | Description |
|---|---|---|
| `POSTGRES_DB` | `car_dw` | Database created on first start of Postgres. |
| `POSTGRES_USER` | `car_user` | Owner of the database. |
| `POSTGRES_PASSWORD` | `change_me` | Password for `car_user`; **set your own**. |
| `POSTGRES_PORT` | `5432` | Host port published by Postgres (used by pgAdmin). |
| `REGISTRATIONS_FILE` | `matriculaciones_202501_valoradas.xlsx` | File **or glob pattern** in `data/` with the registration records (valoradas version). |
| `CARS_FILE` | `CarsDatasets2025.csv` | File in `data/` with the car catalogue. |
| `CO2_HIGH` | `150` | CO2 threshold (g/km) used by the reverse ETL for the high-CO2 profile. |

`.env` is ignored by Git and never committed. Keep the password consistent with what you use in pgAdmin.

`REGISTRATIONS_FILE` accepts a glob pattern to load several files in a single run; matching files are processed in sorted (month) order and folded into one load:

```bash
# Single month (the default above)
docker compose --profile etl run --build --rm etl

# Every 2025 month in one run (shell env overrides .env)
REGISTRATIONS_FILE='matriculaciones_2025*.xlsx' docker compose --profile etl run --build --rm etl
```

When a pattern matches both the plain and the `_valoradas` variant of a month, only the valoradas file is loaded.

## Data

`data/*` is ignored by Git, so the raw datasets ship with the delivery package instead of the repository. Copy them into `data/` before starting the ETL (skip this step if they are already there):

| Dataset (in the package) | Target folder |
|---|---|
| `CarsDatasets2025.csv` (car catalogue) | `data/` |
| `matriculaciones_2025XX_valoradas.xlsx` (DGT registrations + fiscal values, one per month) | `data/` |

```bash
cp CarsDatasets2025.csv data/
cp matriculaciones_2025*.xlsx data/      # all monthly files
```

```cmd
:: Windows
copy CarsDatasets2025.csv data\
copy matriculaciones_2025*.xlsx data\
```

The ETL reads the **valoradas** files, which come with two extra columns:

- `VALOR_FISCAL` – fiscal value of the vehicle in euros → `dw.registrations.boe_price` (strict: NULL when the source has no fiscal value, never replaced by a catalogue price).
- `TIPO_COMBUSTIBLE` – fuel as text (Gasolina, Diésel, Eléctrico, Híbridos…) → `dw.vehicles.fuel_type`, normalised to English labels (Petrol, Diesel, Electric, Hybrid Petrol-Electric, Hybrid Diesel-Electric, Hydrogen, LPG/Ethanol Petrol).

The plain `matriculaciones_2025XX.xlsx` files are kept for reference only; point `REGISTRATIONS_FILE` at any other monthly file — or at a glob pattern such as `matriculaciones_2025*.xlsx` to load every month in a single run.

The datasets are mounted read-only into the ETL container (`./data:/app/data:ro`). Supported inputs are `.csv`, `.txt`, `.xlsx` and `.xls`. If you rename a file, update the matching variable in `.env`.

## Deploy

From the repository root:

```bash
# 1. Start PostgreSQL (DDL is applied automatically on the first run)
docker compose up -d

# 2. Check that Postgres is healthy
docker compose ps

# 3. Run the full chain: ETL → data quality tests → reverse ETL
docker compose --profile etl up --build -d

# 4. Follow the output until the whole chain finishes
docker compose logs -f etl data_quality reverse_etl
```

The three application services are registered behind the Compose profile `etl`, so a plain `docker compose up -d` only starts PostgreSQL with an empty schema. They are chained with `depends_on`: `data_quality` waits for `etl` to finish successfully and `reverse_etl` waits for `data_quality`, so the single command above runs the whole pipeline in order.

When the load succeeds, the `etl` service log ends with:

```
ETL terminado. Registros cargados: <N>; vehículos: <N>; ubicaciones: <N>; fechas: <N>
```

Notes:

- The ETL runs in a single transaction and commits at the end, so the tables look empty until that line appears. Reading the monthly Excel files takes a few minutes.
- The fact table is **row-level**: one row per registered vehicle. `registration_number` is a sequence `1..n` among the rows sharing the same model, date and location — it is not a licence plate.
- Re-running the ETL is idempotent: every row is upserted on its natural key (`dates_id`, `locations_id`, `vehicles_id`, `registration_number`) with the same values instead of being duplicated.
- With a glob pattern all matching files are read in one run and committed together.
- `sql/00_schema.sql` is mounted into `/docker-entrypoint-initdb.d`, so it only executes on the first initialisation of the `postgres_data` volume. Use `docker compose down -v` (see below) if you need to reapply the DDL from scratch.
- A one-off run is also supported: `docker compose --profile etl run --build --rm etl`.

## Data quality tests

`Test/quality_chacks.py` runs 24 SQL assertions in three families:

- **Integrity** – mandatory brand and model, no orphan facts (fact → vehicles, locations, environmental_specifications, dates).
- **Domain** – weight, seats, power, CO2 and price ≥ 0, postal code in (0, 100000], emission level not empty.
- **Volume** – the five tables are non-empty and the date attributes (date_id, month, day, day of week) stay coherent.

It runs automatically after the ETL inside the `etl` profile chain, or on its own:

```bash
docker compose --profile etl run --build data_quality
```

Every assertion writes a row to `dw.data_quality_logs` (created automatically by the runner) with its result, so a clean run shows `failures = 0` for all 24 checks.

## Reverse ETL

`etl/reverse_etl.py` classifies each registration into a `buyer_profile` segment (economic, accessible electrified, combustion standard, premium electrified, premium combustion, high CO2, unclassified) from its BOE price and CO2 emissions, and writes the segment back into `dw.registrations.buyer_profile`. The column is added automatically if it does not exist yet, and the CO2 threshold is configurable with `CO2_HIGH` (default `150`).

It runs automatically after the quality tests in the `etl` profile chain, or on its own:

```bash
docker compose --profile etl run --build reverse_etl
```

When it finishes it prints the distribution of registrations per profile.

## Connect with pgAdmin

1. Open pgAdmin and create a new server: **Object → Create → Server…**
2. In the **Connection** tab fill in:

| Field | Value |
|---|---|
| Host name/address | `localhost` |
| Port | `5432` (or the value of `POSTGRES_PORT`) |
| Maintenance database | `car_dw` |
| Username | `car_user` |
| Password | the value of `POSTGRES_PASSWORD` in `.env` |

3. Browse `car_dw → Schemas → dw → Tables` to find the loaded tables. If pgAdmin runs inside a container on the same Docker network, use `postgres` instead of `localhost` as the host.

## Verify

```sql
-- Row counts (5 tables in schema dw)
SELECT 'vehicles' AS table_name, count(*) FROM dw.vehicles
UNION ALL SELECT 'locations',            count(*) FROM dw.locations
UNION ALL SELECT 'environmental_specs',  count(*) FROM dw.environmental_specifications
UNION ALL SELECT 'dates',                count(*) FROM dw.dates
UNION ALL SELECT 'registrations',        count(*) FROM dw.registrations;

-- One row per registered vehicle: coverage of the fiscal price and CO2 columns
SELECT count(*) AS rows,
       count(boe_price) AS with_price,
       count(co2_emissions) AS with_co2
FROM dw.registrations;

-- Sequence integrity: every (model, location, date) group must hold exactly
-- the sequence 1..n with no gaps or duplicates (expected: 0 broken groups)
SELECT count(*) AS broken_groups
FROM (
    SELECT vehicles_id, locations_id, dates_id, count(*) AS n,
           min(registration_number) AS lo,
           max(registration_number) AS hi,
           count(DISTINCT registration_number) AS distinct_n
    FROM dw.registrations
    GROUP BY vehicles_id, locations_id, dates_id
) g
WHERE g.lo <> 1 OR g.hi <> g.n OR g.distinct_n <> g.n;

-- Sample of the fact table with its measures
SELECT v.brand, v.name, r.dates_id, r.registration_number,
       r.boe_price, r.co2_emissions
FROM dw.registrations r
JOIN dw.vehicles v ON v.vehicle_id = r.vehicles_id
ORDER BY r.dates_id, r.registration_number
LIMIT 10;

-- Average price and CO2 per fuel type (rows without a value are skipped by avg)
SELECT v.fuel_type,
       count(*) AS rows,
       round(avg(r.boe_price)) AS avg_price,
       round(avg(r.co2_emissions)) AS avg_co2
FROM dw.registrations r
JOIN dw.vehicles v ON v.vehicle_id = r.vehicles_id
GROUP BY v.fuel_type
ORDER BY rows DESC;

-- Vehicles by country of the brand
SELECT country, count(*) FROM dw.vehicles GROUP BY country ORDER BY 2 DESC;

-- Electric/hybrid models with consumption data
SELECT brand, name, wh_km_intake, fuel_type
FROM dw.vehicles
WHERE wh_km_intake IS NOT NULL
ORDER BY wh_km_intake
LIMIT 10;

-- Registrations per date
SELECT dates_id, count(*) AS registrations
FROM dw.registrations
GROUP BY dates_id
ORDER BY dates_id;
```

Schema summary (`dw`):

- `dw.vehicles` – model dimension built from the catalogue (base) plus DGT-only models: brand, name, `type`, `weight`, `seats`, `engine`, `battery_capacity` (battery capacity or displacement in cc), `horse_power`, `fuel_type` (normalised to English: Petrol, Diesel, Electric, Hybrid Petrol-Electric, Hybrid Diesel-Electric, Hydrogen, LPG/Ethanol Petrol), `country` (from `etl/brand_countries.csv`, brand → country) and `wh_km_intake` (average non-zero consumption from the DGT file). Catalogue prices stay out of the dimension: the fiscal price lives in the fact table as `boe_price`.
- `dw.locations` – province, municipality and postal code.
- `dw.environmental_specifications` – `emissions_level` (EURO 6AP, EURO 5…; Excel error values such as `#ERROR!` are stored as NULL).
- `dw.dates` – registration date and calendar attributes.
- `dw.registrations` – fact table, **one row per registered vehicle**, identified by (`dates_id`, `locations_id`, `vehicles_id`, `registration_number`). `registration_number` is the sequence `1..n` within the group of rows sharing model, location and date (not a licence plate). Measures: `boe_price` (`VALOR_FISCAL`, strict — NULL when the source has no fiscal value, never a catalogue fallback), `co2_emissions` (g/km from `CO2_ITV`, NULL when absent) and `buyer_profile` (text segment written back by the reverse ETL).
- `dw.data_quality_logs` – support table created by the quality runner: one row per assertion execution (check name, category, result, timestamp). It is not part of the star schema.

## Re-run and reset

```bash
docker compose stop                 # stop the services
docker compose down                 # stop and remove the containers
docker compose down -v              # also drop the postgres_data volume:
                                   # next start reapplies the DDL, then
                                   # run the ETL again to reload the data
```

Re-running the ETL upserts the same rows with the same values (same source → same result), so reloads are safe; with a glob pattern, point `REGISTRATIONS_FILE` at the same pattern to refresh the whole period. Use `down -v` whenever the DDL itself changes, since `00_schema.sql` only runs on a fresh volume.