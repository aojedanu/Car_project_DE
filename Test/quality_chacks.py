
import os
import uuid
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row


# =========================================================
# DATABASE CONNECTION
# =========================================================

def get_connection():
    """
    Connect to PostgreSQL using environment variables.
    Connection errors are fatal: without a database, the
    quality checks cannot be executed.
    """
    return psycopg.connect(
        host=os.getenv("DB_HOST", "postgres"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "car_dw"),
        user=os.getenv("DB_USER", "car_user"),
        password=os.getenv("DB_PASSWORD", "1234"),
        row_factory=dict_row,
    )


# =========================================================
# DATA QUALITY LOG TABLE
# =========================================================

CREATE_LOG_TABLE = """
CREATE TABLE IF NOT EXISTS dw.data_quality_logs (
    log_id BIGSERIAL PRIMARY KEY,
    run_id UUID NOT NULL,
    execution_date TIMESTAMPTZ NOT NULL,
    test_name VARCHAR(100) NOT NULL,
    description TEXT,
    status VARCHAR(20) NOT NULL,
    initial_failures INTEGER NOT NULL DEFAULT 0,
    repaired_records INTEGER NOT NULL DEFAULT 0,
    remaining_failures INTEGER NOT NULL DEFAULT 0,
    error_message TEXT
);
"""


# =========================================================
# DATA QUALITY TESTS
#
# Every check query must return a column named "failures".
#
# repair:
#   - SQL statement if automatic repair is safe.
#   - None if manual intervention is required.
# =========================================================

TESTS = [

    # -----------------------------------------------------
    # 1. INTEGRITY ASSERTIONS
    # -----------------------------------------------------

    {
        "name": "1.1 - Vehicles mandatory attributes",
        "description": "Vehicles must have a non-empty brand and name.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.vehicles
            WHERE brand IS NULL
               OR TRIM(brand) = ''
               OR name IS NULL
               OR TRIM(name) = '';
        """,
        "repair": None,
    },

    {
        "name": "1.2 - Orphan vehicles",
        "description": "Registrations must reference existing vehicles.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.registrations r
            LEFT JOIN dw.vehicles v
                ON r.vehicles_id = v.vehicle_id
            WHERE v.vehicle_id IS NULL;
        """,
        "repair": None,
    },

    {
        "name": "1.3 - Orphan locations",
        "description": "Registrations must reference existing locations.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.registrations r
            LEFT JOIN dw.locations l
                ON r.locations_id = l.location_id
            WHERE l.location_id IS NULL;
        """,
        "repair": None,
    },

    {
        "name": "1.4 - Orphan environmental specifications",
        "description": "Registrations must reference existing environmental specifications.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.registrations r
            LEFT JOIN dw.environmental_specifications e
                ON r.environmental_specifications_id =
                   e.environmentalspec_id
            WHERE e.environmentalspec_id IS NULL;
        """,
        "repair": None,
    },

    {
        "name": "1.5 - Orphan dates",
        "description": "Registrations must reference existing dates.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.registrations r
            LEFT JOIN dw.dates d
                ON r.dates_id = d.date_id
            WHERE d.date_id IS NULL;
        """,
        "repair": None,
    },


    # -----------------------------------------------------
    # 2. DOMAIN ASSERTIONS
    # -----------------------------------------------------

    {
        "name": "2.1 - Negative vehicle weight",
        "description": "Vehicle weight cannot be negative.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.vehicles
            WHERE weight < 0;
        """,
        "repair": """
            UPDATE dw.vehicles
            SET weight = NULL
            WHERE weight < 0;
        """,
    },

    {
        "name": "2.2 - Negative number of seats",
        "description": "The number of seats cannot be negative.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.vehicles
            WHERE seats < 0;
        """,
        "repair": """
            UPDATE dw.vehicles
            SET seats = NULL
            WHERE seats < 0;
        """,
    },

    {
        "name": "2.3 - Negative battery capacity",
        "description": "Battery capacity cannot be negative.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.vehicles
            WHERE battery_capacity < 0;
        """,
        "repair": """
            UPDATE dw.vehicles
            SET battery_capacity = NULL
            WHERE battery_capacity < 0;
        """,
    },

    {
        "name": "2.4 - Negative horse power",
        "description": "Horse power cannot be negative.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.vehicles
            WHERE horse_power < 0;
        """,
        "repair": """
            UPDATE dw.vehicles
            SET horse_power = NULL
            WHERE horse_power < 0;
        """,
    },

    {
        "name": "2.5 - Negative energy consumption",
        "description": "Energy consumption (Wh/km) cannot be negative. Zero is allowed.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.vehicles
            WHERE wh_km_intake < 0;
        """,
        "repair": """
            UPDATE dw.vehicles
            SET wh_km_intake = NULL
            WHERE wh_km_intake < 0;
        """,
    },

    {
        "name": "2.6 - Negative CO2 emissions",
        "description": "CO2 emissions cannot be negative.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.registrations
            WHERE co2_emissions < 0;
        """,
        "repair": """
            UPDATE dw.registrations
            SET co2_emissions = NULL
            WHERE co2_emissions < 0;
        """,
    },

    {
        "name": "2.7 - Negative registration price",
        "description": "Registration price cannot be negative.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.registrations
            WHERE boe_price < 0;
        """,
        "repair": """
            UPDATE dw.registrations
            SET boe_price = NULL
            WHERE boe_price < 0;
        """,
    },

    {
        "name": "2.8 - Invalid registration number",
        "description": "Registration numbers must be positive.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.registrations
            WHERE registration_number <= 0;
        """,
        "repair": None,
    },

    {
        "name": "2.9 - Empty emissions level",
        "description": "A non-null emissions level cannot be an empty string.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.environmental_specifications
            WHERE emissions_level IS NOT NULL
              AND TRIM(emissions_level) = '';
        """,
        "repair": """
            UPDATE dw.environmental_specifications
            SET emissions_level = NULL
            WHERE emissions_level IS NOT NULL
              AND TRIM(emissions_level) = '';
        """,
    },


    # -----------------------------------------------------
    # 3. TEMPORAL ASSERTIONS
    # -----------------------------------------------------

    {
        "name": "3.1 - Future registration dates",
        "description": "Registration dates should not be in the future.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.registrations r
            JOIN dw.dates d
                ON r.dates_id = d.date_id
            WHERE d.date_id > CURRENT_DATE;
        """,
        "repair": None,
    },

    {
        "name": "3.2 - Date identifier consistency",
        "description": "The date identifier must match the registration date stored in the date dimension.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.dates
            WHERE date_id IS DISTINCT FROM registration_date;
        """,
        "repair": None,
    },

    {
        "name": "3.3 - Month consistency",
        "description": "The month attribute must match the date identifier.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.dates
            WHERE month IS DISTINCT FROM
                  EXTRACT(MONTH FROM date_id)::INTEGER;
        """,
        "repair": """
            UPDATE dw.dates
            SET month = EXTRACT(MONTH FROM date_id)::INTEGER
            WHERE month IS DISTINCT FROM
                  EXTRACT(MONTH FROM date_id)::INTEGER;
        """,
    },

    {
        "name": "3.4 - Day consistency",
        "description": "The day attribute must match the date identifier.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.dates
            WHERE day IS DISTINCT FROM
                  EXTRACT(DAY FROM date_id)::INTEGER;
        """,
        "repair": """
            UPDATE dw.dates
            SET day = EXTRACT(DAY FROM date_id)::INTEGER
            WHERE day IS DISTINCT FROM
                  EXTRACT(DAY FROM date_id)::INTEGER;
        """,
    },

    {
        "name": "3.5 - Day of week consistency",
        "description": "The day of week must match the date identifier.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.dates
            WHERE day_of_week IS DISTINCT FROM
                CASE EXTRACT(ISODOW FROM date_id)::INTEGER
                    WHEN 1 THEN 'Monday'
                    WHEN 2 THEN 'Tuesday'
                    WHEN 3 THEN 'Wednesday'
                    WHEN 4 THEN 'Thursday'
                    WHEN 5 THEN 'Friday'
                    WHEN 6 THEN 'Saturday'
                    WHEN 7 THEN 'Sunday'
                END;
        """,
        "repair": """
            UPDATE dw.dates
            SET day_of_week =
                CASE EXTRACT(ISODOW FROM date_id)::INTEGER
                    WHEN 1 THEN 'Monday'
                    WHEN 2 THEN 'Tuesday'
                    WHEN 3 THEN 'Wednesday'
                    WHEN 4 THEN 'Thursday'
                    WHEN 5 THEN 'Friday'
                    WHEN 6 THEN 'Saturday'
                    WHEN 7 THEN 'Sunday'
                END
            WHERE day_of_week IS DISTINCT FROM
                CASE EXTRACT(ISODOW FROM date_id)::INTEGER
                    WHEN 1 THEN 'Monday'
                    WHEN 2 THEN 'Tuesday'
                    WHEN 3 THEN 'Wednesday'
                    WHEN 4 THEN 'Thursday'
                    WHEN 5 THEN 'Friday'
                    WHEN 6 THEN 'Saturday'
                    WHEN 7 THEN 'Sunday'
                END;
        """,
    },


    # -----------------------------------------------------
    # 4. VOLUME ASSERTIONS
    # -----------------------------------------------------

    {
        "name": "4.1 - Vehicles table not empty",
        "description": "The vehicles table must contain records.",
        "check": """
            SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END AS failures
            FROM dw.vehicles;
        """,
        "repair": None,
    },

    {
        "name": "4.2 - Registrations table not empty",
        "description": "The registrations table must contain records.",
        "check": """
            SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END AS failures
            FROM dw.registrations;
        """,
        "repair": None,
    },

    {
        "name": "4.3 - Locations table not empty",
        "description": "The locations table must contain records.",
        "check": """
            SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END AS failures
            FROM dw.locations;
        """,
        "repair": None,
    },

    {
        "name": "4.4 - Environmental specifications table not empty",
        "description": "The environmental specifications table must contain records.",
        "check": """
            SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END AS failures
            FROM dw.environmental_specifications;
        """,
        "repair": None,
    },

    {
        "name": "4.5 - Dates table not empty",
        "description": "The dates table must contain records.",
        "check": """
            SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END AS failures
            FROM dw.dates;
        """,
        "repair": None,
    },


    # -----------------------------------------------------
    # 5. ZIP CODE ASSERTIONS
    # -----------------------------------------------------

    {
        "name": "5.1 - Invalid ZIP code range",
        "description": "ZIP codes must be between 0 and 99999.",
        "check": """
            SELECT COUNT(*) AS failures
            FROM dw.locations
            WHERE zip_code < 0
               OR zip_code > 99999;
        """,
        "repair": """
            UPDATE dw.locations
            SET zip_code = NULL
            WHERE zip_code < 0
               OR zip_code > 99999;
        """,
    },
]

# =========================================================
# EXECUTE A SINGLE TEST
# =========================================================

def execute_check(cur, test):
    cur.execute(test["check"])
    result = cur.fetchone()
    return int(result["failures"])


def run_test(cur, test):
    """
    Execute a test.
    If it fails, attempt its repair (if available).
    Re-run the check to verify the result.
    """

    initial_failures = execute_check(cur, test)

    result = {
        "test_name": test["name"],
        "description": test["description"],
        "status": "PASS",
        "initial_failures": initial_failures,
        "repaired_records": 0,
        "remaining_failures": initial_failures,
        "error_message": None,
    }

    if initial_failures == 0:
        print(f"[PASS] {test['name']}")
        return result

    print(
        f"[FAIL] {test['name']} - "
        f"{initial_failures} problem(s) found."
    )

    # No automatic repair is defined.
    if test["repair"] is None:
        result["status"] = "WARNING"

        print(
            "       Manual investigation required. "
            "No automatic repair performed."
        )

        return result

    # Attempt automatic repair.
    cur.execute(test["repair"])
    repaired_records = max(cur.rowcount, 0)

    # Re-run the test after the repair.
    remaining_failures = execute_check(cur, test)

    result["repaired_records"] = repaired_records
    result["remaining_failures"] = remaining_failures

    if remaining_failures == 0:
        result["status"] = "FIXED"

        print(
            f"[FIXED] {test['name']} - "
            f"{repaired_records} record(s) repaired."
        )
    else:
        result["status"] = "WARNING"

        print(
            f"[WARNING] {test['name']} - "
            f"{remaining_failures} problem(s) remain."
        )

    return result


# =========================================================
# PERSIST RESULTS
# =========================================================

def save_results(cur, run_id, results):
    execution_date = datetime.now(timezone.utc)

    insert_sql = """
        INSERT INTO dw.data_quality_logs (
            run_id,
            execution_date,
            test_name,
            description,
            status,
            initial_failures,
            repaired_records,
            remaining_failures,
            error_message
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s
        );
    """

    for result in results:
        cur.execute(
            insert_sql,
            (
                run_id,
                execution_date,
                result["test_name"],
                result["description"],
                result["status"],
                result["initial_failures"],
                result["repaired_records"],
                result["remaining_failures"],
                result["error_message"],
            ),
        )


# =========================================================
# MAIN EXECUTION
# =========================================================

def run():

    run_id = uuid.uuid4()
    results = []

    print("\n" + "=" * 65)
    print("DATA QUALITY VALIDATION - CAR DATA WAREHOUSE")
    print(f"Run ID: {run_id}")
    print("=" * 65 + "\n")

    # A connection failure is an infrastructure failure.
    # It should not be silently treated as a successful DQ run.
    with get_connection() as connection:

        with connection.cursor() as cur:

            # Create the historical log table if it does not exist.
            cur.execute("CREATE SCHEMA IF NOT EXISTS dw;")
            cur.execute(CREATE_LOG_TABLE)

            for index, test in enumerate(TESTS, start=1):

                savepoint = f"dq_test_{index}"

                cur.execute(f"SAVEPOINT {savepoint};")

                try:
                    result = run_test(cur, test)
                    results.append(result)

                    cur.execute(f"RELEASE SAVEPOINT {savepoint};")

                except Exception as exc:

                    # Roll back only the current test.
                    # Previous successful tests are preserved.
                    cur.execute(
                        f"ROLLBACK TO SAVEPOINT {savepoint};"
                    )
                    cur.execute(
                        f"RELEASE SAVEPOINT {savepoint};"
                    )

                    error_result = {
                        "test_name": test["name"],
                        "description": test["description"],
                        "status": "ERROR",
                        "initial_failures": 0,
                        "repaired_records": 0,
                        "remaining_failures": 0,
                        "error_message": str(exc),
                    }

                    results.append(error_result)

                    print(
                        f"[ERROR] {test['name']} - "
                        f"{exc}"
                    )

            # Store the results of all tests.
            save_results(cur, run_id, results)

    # =====================================================
    # SUMMARY
    # =====================================================

    total = len(results)

    passed = sum(
        result["status"] == "PASS"
        for result in results
    )

    fixed = sum(
        result["status"] == "FIXED"
        for result in results
    )

    warnings = sum(
        result["status"] == "WARNING"
        for result in results
    )

    errors = sum(
        result["status"] == "ERROR"
        for result in results
    )

    repaired = sum(
        result["repaired_records"]
        for result in results
    )

    remaining = sum(
        result["remaining_failures"]
        for result in results
    )

    print("\n" + "=" * 65)
    print("DATA QUALITY SUMMARY")
    print("=" * 65)

    print(f"Total tests:          {total}")
    print(f"Passed:               {passed}")
    print(f"Automatically fixed:  {fixed}")
    print(f"Warnings:             {warnings}")
    print(f"Execution errors:     {errors}")
    print(f"Records repaired:     {repaired}")
    print(f"Remaining failures:   {remaining}")

    print("=" * 65)

    if warnings > 0 or errors > 0 or remaining > 0:
        print(
            "[WARNING] Data quality issues remain. "
            "Check the details above and the log table."
        )
    else:
        print("[SUCCESS] All data quality tests passed.")

    print("\nData quality validation completed.")


# =========================================================
# ENTRY POINT
# =========================================================

if __name__ == "__main__":
    run()
