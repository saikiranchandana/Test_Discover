# Oracle to Snowflake Syntax Conversion & Unit Testing Report

**Input Script**: `ddl_files\orders.sql`
**Session ID**: `e44f536a-2e9f-43ed-a7f8-7ccc8e99dc18`
**Overall Compatibility Score**: **88.5%**

## Converted Database Objects

| Object Name | Object Type | Warnings |
| --- | --- | --- |
| `orders` | `table` | Snowflake does NOT enforce PRIMARY KEY, UNIQUE, or FOREIGN KEY constraints (except NOT NULL). They are informational only, so uniqueness of order_id and referential integrity to customers(customer_id) will not be enforced at load/insert time - application-level enforcement is required., The referenced table 'customers' with column 'customer_id' must exist before this statement runs, otherwise the FOREIGN KEY definition will fail., Verify whether order_date needs a time component; if so, switch DATE to TIMESTAMP_NTZ to avoid silent loss of time data during migration. |

## Automated Unit Test Cases

| Test ID | Target Object | Test Type | SQL Assertion |
| --- | --- | --- | --- |
| `TEST_ORDERS_001` | `orders` | `existence_check` | `SELECT COUNT(*) AS obj_count FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'ORDERS' AND TABLE_TYPE = 'BASE TABLE';` |
| `TEST_ORDERS_002` | `orders` | `column_existence_check` | `SELECT COUNT(*) AS col_count FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'ORDERS' AND COLUMN_NAME IN ('ORDER_ID','CUSTOMER_ID','ORDER_DATE','TOTAL_AMOUNT','STATUS');` |
| `TEST_ORDERS_003` | `orders` | `datatype_check` | `SELECT COUNT(*) AS mismatch_count FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'ORDERS' AND NOT ( (COLUMN_NAME='ORDER_ID' AND DATA_TYPE='NUMBER') OR (COLUMN_NAME='CUSTOMER_ID' AND DATA_TYPE='NUMBER') OR (COLUMN_NAME='ORDER_DATE' AND DATA_TYPE='DATE') OR (COLUMN_NAME='TOTAL_AMOUNT' AND DATA_TYPE='NUMBER' AND NUMERIC_PRECISION=10 AND NUMERIC_SCALE=2) OR (COLUMN_NAME='STATUS' AND DATA_TYPE='TEXT' AND CHARACTER_MAXIMUM_LENGTH=20) );` |
| `TEST_ORDERS_004` | `orders` | `nullability_check` | `SELECT COUNT(*) AS nullable_required FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'ORDERS' AND COLUMN_NAME IN ('ORDER_DATE','TOTAL_AMOUNT','STATUS') AND IS_NULLABLE = 'YES';` |
| `TEST_ORDERS_005` | `orders` | `primary_key_check` | `SHOW PRIMARY KEYS IN TABLE orders;` |
| `TEST_ORDERS_006` | `orders` | `foreign_key_check` | `SHOW IMPORTED KEYS IN TABLE orders;` |
| `TEST_ORDERS_007` | `orders` | `primary_key_uniqueness` | `SELECT COUNT(*) AS dup_count FROM (SELECT order_id FROM orders GROUP BY order_id HAVING COUNT(*) > 1);` |
| `TEST_ORDERS_008` | `orders` | `primary_key_not_null` | `SELECT COUNT(*) AS null_pk_count FROM orders WHERE order_id IS NULL;` |
| `TEST_ORDERS_009` | `orders` | `not_null_data_integrity` | `SELECT COUNT(*) AS violation_count FROM orders WHERE order_date IS NULL OR total_amount IS NULL OR status IS NULL;` |
| `TEST_ORDERS_010` | `orders` | `referential_integrity_data` | `SELECT COUNT(*) AS orphan_count FROM orders o LEFT JOIN customers c ON o.customer_id = c.customer_id WHERE o.customer_id IS NOT NULL AND c.customer_id IS NULL;` |
| `TEST_ORDERS_011` | `orders` | `insert_valid_row` | `INSERT INTO orders (order_id, customer_id, order_date, total_amount, status) SELECT 999001, NULL, CURRENT_DATE(), 123.45, 'NEW'; SELECT COUNT(*) AS inserted FROM orders WHERE order_id = 999001; DELETE FROM orders WHERE order_id = 999001;` |
| `TEST_ORDERS_012` | `orders` | `not_null_insert_rejection` | `INSERT INTO orders (order_id, customer_id, order_date, total_amount, status) SELECT 999002, NULL, CURRENT_DATE(), 50.00, NULL;` |
| `TEST_ORDERS_013` | `orders` | `decimal_scale_check` | `SELECT COUNT(*) AS out_of_bounds FROM orders WHERE ABS(total_amount) >= 100000000;` |

## Unconverted / Degraded Features

- PRIMARY KEY enforcement on order_id - Snowflake stores the constraint as metadata only and does not enforce uniqueness at insert/load time
- FOREIGN KEY referential integrity to customers(customer_id) - Snowflake does not enforce FK constraints; orphan rows can be inserted
- Oracle DATE time-of-day component - order_date mapped to Snowflake DATE (date-only); any embedded time component would be silently dropped if the source actually stored time

## Manual Review Items

- Implement application-level or ETL-level enforcement of order_id uniqueness and customer_id referential integrity, since Snowflake treats PK/FK as informational only. Tests TEST_ORDERS_006 (SHOW IMPORTED KEYS) and TEST_ORDERS_005 only validate constraint metadata, not actual enforcement - add data-level dedup and orphan guards to the load pipeline.
- Confirm order_date semantics with source data profiling; if any time-of-day values exist in the Oracle DATE column, change the Snowflake type from DATE to TIMESTAMP_NTZ before migration to prevent silent time loss.
- Ensure the referenced 'customers' table (with customer_id) is deployed before 'orders'; the FOREIGN KEY clause and CREATE OR REPLACE ordering will fail if the dependency is absent. Validate deployment/dependency ordering in the orchestrator.
- Complete the datatype-check test TEST_ORDERS_003 - its sql_assertion contains a placeholder (NOT (...)) and does not actually assert INT/DECIMAL(10,2)/VARCHAR(20) datatypes; fill in the precision/scale/length predicates so the test is executable and meaningful.
- Review use of CREATE OR REPLACE TABLE for production deployment - it drops and recreates the table, destroying existing data and dependent objects; consider CREATE TABLE IF NOT EXISTS or migration-safe DDL for non-initial deployments.
- Verify TEST_ORDERS_013 decimal bound (ABS >= 100000000 for DECIMAL(10,2)) accounts for scale correctly (max magnitude is 99999999.99); the threshold is correct but confirm negative values and rounding behavior are intended to be allowed.
