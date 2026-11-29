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
│   └── main.py              # ETL/ELT pipeline (reads data, inserts into dw.*)
└── data/                    # Datasets are copied here
    ├── CarsDatasets2025.csv            # Car catalogue (~1.2k rows)
    └── matriculaciones_202501.xlsx      # DGT registrations January 2025 (~125k rows)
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
REGISTRATIONS_FILE=matriculaciones_202501.xlsx
CARS_FILE=CarsDatasets2025.csv
```

| Variable | Default | Description |
|---|---|---|
| `POSTGRES_DB` | `car_dw` | Database created on first start of Postgres. |
| `POSTGRES_USER` | `car_user` | Owner of the database. |
| `POSTGRES_PASSWORD` | `change_me` | Password for `car_user`; **set your own**. |
| `POSTGRES_PORT` | `5432` | Host port published by Postgres (used by pgAdmin). |
| `REGISTRATIONS_FILE` | `matriculaciones_202501.xlsx` | File in `data/` with the registration records. |
| `CARS_FILE` | `CarsDatasets2025.csv` | File in `data/` with the car catalogue. |

`.env` is ignored by Git and never committed. Keep the password consistent with what you use in pgAdmin.

## Data

`data/*` is ignored by Git, so the raw datasets ship with the delivery package instead of the repository. Copy them into `data/` before starting the ETL (skip this step if they are already there):

| Dataset (in the package) | Target folder |
|---|---|
| `CarsDatasets2025.csv` (~122 KB, car catalogue) | `data/` |
| `matriculaciones_202501.xlsx` (~27 MB, DGT registrations) | `data/` |

```bash
cp CarsDatasets2025.csv matriculaciones_202501.xlsx data/
```

```cmd
:: Windows
copy CarsDatasets2025.csv data\
copy matriculaciones_202501.xlsx data\
```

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
ETL terminado. Filas de matriculación procesadas: 125xxx
```

Notes:

- The ETL runs in a single transaction and commits at the end, so the tables look empty until that line appears. A run over the full dataset takes several minutes.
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

-- Sample of the fact table
SELECT * FROM dw.registrations LIMIT 10;

-- Most expensive vehicles from the catalogue
SELECT brand, name, mean_price
FROM dw.vehicles
ORDER BY mean_price DESC NULLS LAST
LIMIT 10;

-- Registrations per date
SELECT dates_id, sum(registration_number) AS units
FROM dw.registrations
GROUP BY dates_id
ORDER BY dates_id
LIMIT 10;
```
## Re-run and reset

```bash
docker compose stop                 # stop the services
docker compose down                 # stop and remove the containers
docker compose down -v              # also drop the postgres_data volume:
                                   # next start reapplies the DDL, then
                                   # run the ETL again to reload the data
```