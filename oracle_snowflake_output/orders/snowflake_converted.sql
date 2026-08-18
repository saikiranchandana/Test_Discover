-- Converted Snowflake target SQL
-- Source Oracle input: ddl_files\orders.sql
-- Session: e44f536a-2e9f-43ed-a7f8-7ccc8e99dc18

-- OBJECT: ORDERS (table)
-- NOTE: Used CREATE OR REPLACE TABLE for idempotent redeployment in Snowflake (Oracle has no direct equivalent).
-- NOTE: Mapped INT, DECIMAL(10,2) and VARCHAR(20) directly - Snowflake supports these types natively (INT is an alias for NUMBER(38,0)).
-- NOTE: Kept order_date as DATE. Oracle's DATE type always carries a time-of-day component; if this column is used to store a time as well, change it to TIMESTAMP_NTZ. Based on the column name it appears to hold a calendar date only, so DATE is retained.
-- NOTE: PRIMARY KEY and FOREIGN KEY constraints are preserved as written. Snowflake accepts and stores these constraints for metadata/documentation purposes.
-- NOTE: NOT NULL constraints are preserved and are enforced by Snowflake.
-- WARNING: Snowflake does NOT enforce PRIMARY KEY, UNIQUE, or FOREIGN KEY constraints (except NOT NULL). They are informational only, so uniqueness of order_id and referential integrity to customers(customer_id) will not be enforced at load/insert time - application-level enforcement is required.
-- WARNING: The referenced table 'customers' with column 'customer_id' must exist before this statement runs, otherwise the FOREIGN KEY definition will fail.
-- WARNING: Verify whether order_date needs a time component; if so, switch DATE to TIMESTAMP_NTZ to avoid silent loss of time data during migration.
CREATE OR REPLACE TABLE orders (
    order_id INT PRIMARY KEY,
    customer_id INT,
    order_date DATE NOT NULL,
    total_amount DECIMAL(10, 2) NOT NULL,
    status VARCHAR(20) NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

