-- Converted Snowflake target SQL
-- Source Oracle input: ddl_files\customers.sql
-- Session: 86c2fc31-6b30-4daf-b6eb-00b582c62c41

-- OBJECT: CUSTOMERS (TABLE)
-- NOTE: INT for customer_id retained; Snowflake maps INT to NUMBER(38,0) internally.
-- NOTE: DECIMAL(10,2) for credit_limit rewritten as NUMBER(10,2), Snowflake's canonical fixed-point type (DECIMAL is an accepted synonym, but NUMBER is idiomatic).
-- NOTE: registration_date and last_purchase_date kept as DATE since they store calendar dates only (no time-of-day component implied by the names).
-- NOTE: created_at and updated_at mapped from Oracle TIMESTAMP to TIMESTAMP_NTZ (no time-zone), Snowflake's equivalent for a plain wall-clock timestamp.
-- NOTE: DEFAULT CURRENT_TIMESTAMP rewritten as DEFAULT CURRENT_TIMESTAMP() using Snowflake's function-call syntax.
-- NOTE: PRIMARY KEY and UNIQUE constraints are preserved syntactically; note that in Snowflake these are metadata-only and NOT enforced (except NOT NULL).
-- WARNING: PRIMARY KEY and UNIQUE constraints are not enforced by Snowflake - uniqueness/duplicates must be validated by the ETL/application layer.
-- WARNING: Oracle's DEFAULT CURRENT_TIMESTAMP on updated_at only sets a value on INSERT; Oracle relies on a trigger for auto-update-on-modify. Snowflake has no on-update trigger, so updated_at will not refresh automatically on UPDATE - handle in the application or via a MERGE/Task.
CREATE TABLE customers (
    customer_id INT PRIMARY KEY,
    customer_name VARCHAR(100) NOT NULL,
    email VARCHAR(255) UNIQUE,
    phone VARCHAR(50),
    country VARCHAR(100),
    state VARCHAR(100),
    city VARCHAR(100),
    postal_code VARCHAR(20),
    account_status VARCHAR(20) DEFAULT 'ACTIVE',
    credit_limit NUMBER(10, 2),
    registration_date DATE NOT NULL,
    last_purchase_date DATE,
    created_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP(),
    updated_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

