import os
import sys

import psycopg
from psycopg.rows import dict_row

ELECTRIFIED = ["Electric", "Hybrid Petrol-Electric",
               "Hybrid Diesel-Electric", "Hydrogen"]
CO2_HIGH = float(os.getenv("CO2_HIGH", "150"))      # g/km
Q_LOW = float(os.getenv("PRICE_Q_LOW", "0.33"))
Q_HIGH = float(os.getenv("PRICE_Q_HIGH", "0.66"))

def conn():
    return psycopg.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "car_dw"),
        user=os.getenv("DB_USER", "car_user"),
        password=os.getenv("DB_PASSWORD"),
        row_factory=dict_row,
    )

UPDATE_SQL = """
WITH base AS (
  SELECT r.registration_id, r.boe_price, r.co2_emissions, v.fuel_type,
         (v.fuel_type = ANY(%(elec)s)) AS is_elec
  FROM dw.registrations r
  JOIN dw.vehicles v ON v.vehicle_id = r.vehicles_id
), calc AS (
  SELECT registration_id,
    CASE
      WHEN fuel_type IS NULL OR boe_price IS NULL THEN 'Sin clasificar'
      WHEN is_elec AND boe_price >= %(hi)s        THEN 'Premium electrificado'
      WHEN is_elec                                THEN 'Electrificado accesible'
      WHEN boe_price >= %(hi)s                    THEN 'Premium de combustion'
      WHEN co2_emissions >= %(co2)s               THEN 'Alto CO2 y precio medio-bajo'
      WHEN boe_price < %(lo)s                     THEN 'Economico de combustion'
      ELSE 'Combustion estandar'
    END AS profile
  FROM base
)
UPDATE dw.registrations r
SET buyer_profile = c.profile
FROM calc c
WHERE c.registration_id = r.registration_id
  AND r.buyer_profile IS DISTINCT FROM c.profile
"""

def run():
    with conn() as connection:
        with connection.cursor() as cur:
            cur.execute("ALTER TABLE dw.registrations "
                        "ADD COLUMN IF NOT EXISTS buyer_profile TEXT")

            cur.execute("""
                SELECT percentile_cont(%s::float8[]) WITHIN GROUP (ORDER BY boe_price) AS q
                FROM dw.registrations WHERE boe_price > 0
            """, ([Q_LOW, Q_HIGH],))
            q = cur.fetchone()["q"]
            if not q or q[0] is None:
                raise RuntimeError("No hay boe_price para calcular percentiles")
            lo, hi = q
            print(f"Thresholds: price_low(P{Q_LOW*100:.0f})={lo:.0f} "
                  f"price_high(P{Q_HIGH*100:.0f})={hi:.0f} co2_high={CO2_HIGH}")

            cur.execute(UPDATE_SQL, {"elec": ELECTRIFIED, "lo": lo,
                                     "hi": hi, "co2": CO2_HIGH})
            print(f"Rows updated: {cur.rowcount}")

            cur.execute("""
                SELECT buyer_profile, COUNT(*) AS n,
                       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
                FROM dw.registrations GROUP BY 1 ORDER BY n DESC
            """)
            for r in cur.fetchall():
                print(f"  {r['buyer_profile']!s:32} {r['n']:>10} {r['pct']:>6}%")
        connection.commit()

if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"ERROR reverse ETL: {exc}", file=sys.stderr)
        raise