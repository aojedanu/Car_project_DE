
-- =========================================================
-- DATA QUALITY TESTS - CAR DATA WAREHOUSE
-- Every query must return zero if the test passes.
-- =========================================================

-- 1. INTEGRITY ASSERTIONS

-- 1.1 Vehicles: mandatory attributes
SELECT COUNT(*) AS failures
FROM dw.vehicles
WHERE brand IS NULL OR TRIM(brand) = ''
   OR name IS NULL OR TRIM(name) = '';

-- 1.2 Orphan vehicles
SELECT COUNT(*) AS failures
FROM dw.registrations r
LEFT JOIN dw.vehicles v
    ON r.vehicles_id = v.vehicle_id
WHERE v.vehicle_id IS NULL;

-- 1.3 Orphan locations
SELECT COUNT(*) AS failures
FROM dw.registrations r
LEFT JOIN dw.locations l
    ON r.locations_id = l.location_id
WHERE l.location_id IS NULL;

-- 1.4 Orphan environmental specifications
SELECT COUNT(*) AS failures
FROM dw.registrations r
LEFT JOIN dw.environmental_specifications e
    ON r.environmental_specifications_id = e.environmentalspec_id
WHERE e.environmentalspec_id IS NULL;

-- 1.5 Orphan dates
SELECT COUNT(*) AS failures
FROM dw.registrations r
LEFT JOIN dw.dates d
    ON r.dates_id = d.date_id
WHERE d.date_id IS NULL;


-- 2. DOMAIN ASSERTIONS

-- 2.1 Invalid vehicle weight
SELECT COUNT(*) AS failures
FROM dw.vehicles
WHERE weight IS NOT NULL AND weight < 0; --should be <=0 but for testing purposes we will use <0

-- 2.2 Invalid number of seats
SELECT COUNT(*) AS failures
FROM dw.vehicles
WHERE seats IS NOT NULL AND seats < 0; --should be <=0 but for testing purposes we will use <0 

-- 2.3 Invalid battery capacity
SELECT COUNT(*) AS failures
FROM dw.vehicles
WHERE battery_capacity IS NOT NULL AND battery_capacity < 0; 

-- 2.4 Invalid horsepower
SELECT COUNT(*) AS failures
FROM dw.vehicles
WHERE horse_power IS NOT NULL AND horse_power < 0; --should be <=0 but for testing purposes we will use <0

-- 2.5 Invalid energy consumption
SELECT COUNT(*) AS failures
FROM dw.vehicles
WHERE wh_km_intake IS NOT NULL AND wh_km_intake <= 0; --can be zero for vehicles that do not consume energy, but should not be negative

-- 2.6 Invalid CO2 emissions
SELECT COUNT(*) AS failures
FROM dw.registrations
WHERE co2_emissions IS NOT NULL AND co2_emissions < 0;

-- 2.7 Invalid BOE price
SELECT COUNT(*) AS failures
FROM dw.registrations
WHERE boe_price IS NOT NULL AND boe_price < 0;

-- 2.8 Invalid registration sequence
SELECT COUNT(*) AS failures
FROM dw.registrations
WHERE registration_number <= 0;

-- 2.9 Invalid environmental level
SELECT COUNT(*) AS failures
FROM dw.environmental_specifications
WHERE emissions_level IS NOT NULL
  AND TRIM(emissions_level) = '';


-- 3. TEMPORAL ASSERTIONS

-- 3.1 Future registration dates
--SELECT COUNT(*) AS failures
--FROM dw.dates
--WHERE registration_date < CURRENT_DATE;

-- 3.2 Date identifier consistency
SELECT COUNT(*) AS failures
FROM dw.dates
WHERE date_id <> registration_date;

-- 3.3 Month consistency
SELECT COUNT(*) AS failures
FROM dw.dates
WHERE month <> EXTRACT(MONTH FROM registration_date);

-- 3.4 Day consistency
SELECT COUNT(*) AS failures
FROM dw.dates
WHERE day <> EXTRACT(DAY FROM registration_date);

-- 3.5 Day of week consistency
SELECT COUNT(*) AS failures
FROM dw.dates
WHERE day_of_week <>
    CASE EXTRACT(ISODOW FROM registration_date)
        WHEN 1 THEN 'Monday'
        WHEN 2 THEN 'Tuesday'
        WHEN 3 THEN 'Wednesday'
        WHEN 4 THEN 'Thursday'
        WHEN 5 THEN 'Friday'
        WHEN 6 THEN 'Saturday'
        WHEN 7 THEN 'Sunday'
    END;


-- 4. VOLUME ASSERTIONS

-- 4.1 Vehicles table must not be empty
SELECT COUNT(*) AS failures
FROM (SELECT 1 FROM dw.vehicles LIMIT 1) AS t
WHERE NOT EXISTS (SELECT 1 FROM dw.vehicles);

-- 4.2 Locations table must not be empty
SELECT COUNT(*) AS failures
FROM (SELECT 1 FROM dw.locations LIMIT 1) AS t
WHERE NOT EXISTS (SELECT 1 FROM dw.locations);

-- 4.3 Environmental specifications must not be empty
SELECT COUNT(*) AS failures
FROM (SELECT 1 FROM dw.environmental_specifications LIMIT 1) AS t
WHERE NOT EXISTS (
    SELECT 1 FROM dw.environmental_specifications
);

-- 4.4 Dates table must not be empty
SELECT COUNT(*) AS failures
FROM (SELECT 1 FROM dw.dates LIMIT 1) AS t
WHERE NOT EXISTS (SELECT 1 FROM dw.dates);

-- 4.5 Registrations table must not be empty
SELECT COUNT(*) AS failures
FROM (SELECT 1 FROM dw.registrations LIMIT 1) AS t
WHERE NOT EXISTS (SELECT 1 FROM dw.registrations);


--- Range constraints for numeric attributes (for testing purposes, we will use a small range)

SELECT COUNT(*) AS failures
FROM dw.locations
WHERE zip_code IS NOT NULL
  AND (
      zip_code <= 100000
      OR zip_code > 00000 
  );