# Car_project_DE

Data warehouse with a star schema for car matriculation in Spain during 2025, loaded from the DGT registration dataset and an open car catalogue.

This snapshot is fully reproducible: it contains the source code (`docker-compose.yml`, `Dockerfile`), the DDL script, the ETL pipeline and the raw datasets of the delivery package. With Docker installed you can go from a fresh copy to a populated database in a few commands.

## Repository layout

```
Car_project_DE/
├── docker-compose.yml       # Services: postgres + etl (profile "etl")
├── Dockerfile               # Python 3.12 image that runs the ETL
├── requirements.txt         # pandas, openpyxl, psycopg
├── .env                     # Local configuration (create it, see below; ignored by Git)
├── sql/
│   └── 00_schema.sql        # DDL: creates schema `dw` and all tables
├── etl/
│   ├── main.py              # ETL/ELT pipeline (reads data, inserts into dw.*)
│   └── brand_countries.csv  # Brand → country mapping for dw.vehicles.country
└── data/                    # Datasets are copied here (ignored by Git)
    ├── CarsDatasets2025.csv                      # Car catalogue (~1.2k models)
    ├── matriculaciones_202501.xlsx               # Raw DGT registrations, January 2025 (~125k rows)
    └── matriculaciones_202501_valoradas.xlsx      # DGT registrations with VALOR_FISCAL and TIPO_COMBUSTIBLE (ETL input)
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
| `REGISTRATIONS_FILE` | `matriculaciones_202501_valoradas.xlsx` | File in `data/` with the registration records (valoradas version). |
| `CARS_FILE` | `CarsDatasets2025.csv` | File in `data/` with the car catalogue. |

`.env` is ignored by Git and never committed. Keep the password consistent with what you use in pgAdmin.

## Data

`data/*` is ignored by Git, so the raw datasets ship with the delivery package instead of the repository. Copy them into `data/` before starting the ETL (skip this step if they are already there):

| Dataset (in the package) | Target folder |
|---|---|
| `CarsDatasets2025.csv` (~122 KB, car catalogue) | `data/` |
| `matriculaciones_202501_valoradas.xlsx` (~34 MB, DGT registrations + fiscal values) | `data/` |

```bash
cp CarsDatasets2025.csv matriculaciones_202501_valoradas.xlsx data/
```

```cmd
:: Windows
copy CarsDatasets2025.csv data\
copy matriculaciones_202501_valoradas.xlsx data\
```

The ETL reads the **valoradas** file, which comes with two extra columns:

- `VALOR_FISCAL` – fiscal value of the vehicle in euros (~80% coverage) → `dw.registrations.price`.
- `TIPO_COMBUSTIBLE` – fuel as text (Gasolina, Diésel, Eléctrico, Híbridos…) → `dw.vehicles.fuel_type`.

The plain `matriculaciones_202501.xlsx` is kept for reference only; point `REGISTRATIONS_FILE` at any other monthly file to load a different period.

The datasets are mounted read-only into the ETL container (`./data:/app/data:ro`). Supported inputs are `.csv`, `.txt`, `.xlsx` and `.xls`. If you rename a file, update the matching variable in `.env`.

## Deploy

From the repository root:

```bash
# 1. Start PostgreSQL (DDL is applied automatically on the first run)
docker compose up -d

# 2. Check that Postgres is healthy
docker compose ps

# 3. Run the ETL
docker compose --profile etl up --build -d

# 4. Follow the ETL output until it finishes
docker compose logs -f etl
```

The ETL is registered behind the Compose profile `etl`, so a plain `docker compose up -d` only starts PostgreSQL with an empty schema.

When the load succeeds the logs end with:

```
ETL terminado. Matriculaciones procesadas: 123842; hechos agregados: 94836; vehículos: 8516; ubicaciones: 9907; fechas: 30
```

Notes:

- The ETL runs in a single transaction and commits at the end, so the tables look empty until that line appears. Aggregating January 2025 (~125k rows) takes a few minutes.
- The fact table is aggregated: one row per vehicle/location/emissions-level/date combination, with `registration_number` = number of registrations in the group, `price` = average of `VALOR_FISCAL` (falling back to the catalogue price, then NULL) and `co2_emissions` = average CO2 of the group.
- Re-running the ETL is idempotent: the aggregated values are overwritten with the same numbers instead of being double-counted.
- `sql/00_schema.sql` is mounted into `/docker-entrypoint-initdb.d`, so it only executes on the first initialisation of the `postgres_data` volume. Use `docker compose down -v` (see below) if you need to reapply the DDL from scratch.
- A one-off run is also supported: `docker compose --profile etl run --build --rm etl`.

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

-- Total units loaded (sum of the aggregated counts must equal the source rows)
SELECT sum(registration_number) AS units FROM dw.registrations;

-- Sample of the fact table with its measures
SELECT v.brand, v.name, r.dates_id, r.registration_number AS units,
       r.price, r.co2_emissions
FROM dw.registrations r
JOIN dw.vehicles v ON v.vehicle_id = r.vehicles_id
ORDER BY r.registration_number DESC
LIMIT 10;

-- Models with several registrations in the same group (count > 1)
SELECT count(*) AS multi_unit_groups
FROM dw.registrations
WHERE registration_number > 1;

-- Average price and CO2 per fuel type
SELECT v.fuel_type,
       count(*) AS groups,
       round(avg(r.price)) AS avg_price,
       round(avg(r.co2_emissions)) AS avg_co2
FROM dw.registrations r
JOIN dw.vehicles v ON v.vehicle_id = r.vehicles_id
GROUP BY v.fuel_type
ORDER BY groups DESC;

-- Vehicles by country of the brand
SELECT country, count(*) FROM dw.vehicles GROUP BY country ORDER BY 2 DESC;

-- Electric/hybrid models with consumption data
SELECT brand, name, wh_km_intake, fuel_type
FROM dw.vehicles
WHERE wh_km_intake IS NOT NULL
ORDER BY wh_km_intake
LIMIT 10;

-- Registrations per date
SELECT dates_id, sum(registration_number) AS units
FROM dw.registrations
GROUP BY dates_id
ORDER BY dates_id;
```

Schema summary (`dw`):

- `dw.vehicles` – model dimension built from the catalogue (base) plus DGT-only models: brand, name, `type`, `weight`, `seats`, `engine`, `battery_capacity` (battery capacity or displacement in cc), `horse_power`, `fuel_type` (from `TIPO_COMBUSTIBLE`), `country` (from `etl/brand_countries.csv`, brand → country) and `wh_km_intake` (average non-zero consumption from the DGT file). Catalogue prices stay out of the dimension: price lives in the fact table.
- `dw.locations` – province, municipality and postal code.
- `dw.environmental_specifications` – `emissions_level` (EURO 6AP, EURO 5…; Excel error values such as `#ERROR!` are stored as NULL).
- `dw.dates` – registration date and calendar attributes.
- `dw.registrations` – fact table, **one row per vehicle/location/emissions-level/date combination**, with measures `registration_number` (number of registrations aggregated in the group), `price` (`VALOR_FISCAL`, falling back to the catalogue price, else NULL) and `co2_emissions` (average CO2 of the group).
## Re-run and reset

```bash
docker compose stop                 # stop the services
docker compose down                 # stop and remove the containers
docker compose down -v              # also drop the postgres_data volume:
                                   # next start reapplies the DDL, then
                                   # run the ETL again to reload the data
```

Re-running the ETL overwrites each fact group with freshly aggregated values (same source → same result), so reloads are safe. Use `down -v` whenever the DDL itself changes, since `00_schema.sql` only runs on a fresh volume.