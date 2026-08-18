# Oracle to Snowflake Syntax Conversion & Unit Testing Report

**Input Script**: `ddl_files\customers.sql`
**Session ID**: `86c2fc31-6b30-4daf-b6eb-00b582c62c41`
**Overall Compatibility Score**: **90.0%**

## Converted Database Objects

| Object Name | Object Type | Warnings |
| --- | --- | --- |
| `customers` | `TABLE` | PRIMARY KEY and UNIQUE constraints are not enforced by Snowflake - uniqueness/duplicates must be validated by the ETL/application layer., Oracle's DEFAULT CURRENT_TIMESTAMP on updated_at only sets a value on INSERT; Oracle relies on a trigger for auto-update-on-modify. Snowflake has no on-update trigger, so updated_at will not refresh automatically on UPDATE - handle in the application or via a MERGE/Task. |

## Automated Unit Test Cases

| Test ID | Target Object | Test Type | SQL Assertion |
| --- | --- | --- | --- |
| `TC_CUSTOMERS_001` | `customers` | `existence_check` | `SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'CUSTOMERS' AND TABLE_TYPE = 'BASE TABLE';` |
| `TC_CUSTOMERS_002` | `customers` | `column_count_check` | `SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS';` |
| `TC_CUSTOMERS_003` | `customers` | `column_datatype_check` | `SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND ( (COLUMN_NAME = 'CUSTOMER_ID' AND DATA_TYPE = 'NUMBER') OR (COLUMN_NAME = 'CUSTOMER_NAME' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 100) OR (COLUMN_NAME = 'EMAIL' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 255) OR (COLUMN_NAME = 'PHONE' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 50) OR (COLUMN_NAME = 'COUNTRY' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 100) OR (COLUMN_NAME = 'STATE' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 100) OR (COLUMN_NAME = 'CITY' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 100) OR (COLUMN_NAME = 'POSTAL_CODE' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 20) OR (COLUMN_NAME = 'ACCOUNT_STATUS' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 20) OR (COLUMN_NAME = 'CREDIT_LIMIT' AND DATA_TYPE = 'NUMBER' AND NUMERIC_PRECISION = 10 AND NUMERIC_SCALE = 2) OR (COLUMN_NAME = 'REGISTRATION_DATE' AND DATA_TYPE = 'DATE') OR (COLUMN_NAME = 'LAST_PURCHASE_DATE' AND DATA_TYPE = 'DATE') OR (COLUMN_NAME = 'CREATED_AT' AND DATA_TYPE = 'TIMESTAMP_NTZ') OR (COLUMN_NAME = 'UPDATED_AT' AND DATA_TYPE = 'TIMESTAMP_NTZ') );` |
| `TC_CUSTOMERS_004` | `customers` | `nullability_check` | `SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND COLUMN_NAME IN ('CUSTOMER_ID','CUSTOMER_NAME','REGISTRATION_DATE') AND IS_NULLABLE = 'NO';` |
| `TC_CUSTOMERS_005` | `customers` | `nullability_check` | `SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND COLUMN_NAME IN ('EMAIL','PHONE','COUNTRY','STATE','CITY','POSTAL_CODE','ACCOUNT_STATUS','CREDIT_LIMIT','LAST_PURCHASE_DATE','CREATED_AT','UPDATED_AT') AND IS_NULLABLE = 'YES';` |
| `TC_CUSTOMERS_006` | `customers` | `primary_key_check` | `SHOW PRIMARY KEYS IN TABLE customers; SELECT COUNT(*) AS cnt FROM TABLE(RESULT_SCAN(LAST_QUERY_ID())) WHERE "column_name" = 'CUSTOMER_ID';` |
| `TC_CUSTOMERS_007` | `customers` | `unique_constraint_check` | `SHOW UNIQUE KEYS IN TABLE customers; SELECT COUNT(*) AS cnt FROM TABLE(RESULT_SCAN(LAST_QUERY_ID())) WHERE "column_name" = 'EMAIL';` |
| `TC_CUSTOMERS_008` | `customers` | `default_value_check` | `SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND COLUMN_NAME = 'ACCOUNT_STATUS' AND COLUMN_DEFAULT = '''ACTIVE''';` |
| `TC_CUSTOMERS_009` | `customers` | `default_value_check` | `SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND COLUMN_NAME IN ('CREATED_AT','UPDATED_AT') AND UPPER(COLUMN_DEFAULT) LIKE 'CURRENT_TIMESTAMP%';` |
| `TC_CUSTOMERS_010` | `customers` | `default_value_functional_check` | `INSERT INTO customers (customer_id, customer_name, registration_date) VALUES (900001, 'Default Test', CURRENT_DATE()); SELECT COUNT(*) AS cnt FROM customers WHERE customer_id = 900001 AND account_status = 'ACTIVE' AND created_at IS NOT NULL AND updated_at IS NOT NULL;` |
| `TC_CUSTOMERS_011` | `customers` | `not_null_enforcement_check` | `INSERT INTO customers (customer_id, customer_name, registration_date) VALUES (900002, NULL, CURRENT_DATE());` |
| `TC_CUSTOMERS_012` | `customers` | `not_null_enforcement_check` | `INSERT INTO customers (customer_id, customer_name, registration_date) VALUES (900003, 'Reg Null Test', NULL);` |
| `TC_CUSTOMERS_013` | `customers` | `credit_limit_precision_check` | `INSERT INTO customers (customer_id, customer_name, registration_date, credit_limit) VALUES (900004, 'Credit Test', CURRENT_DATE(), 12345.678); SELECT credit_limit AS val FROM customers WHERE customer_id = 900004;` |
| `TC_CUSTOMERS_014` | `customers` | `unique_enforcement_check` | `SELECT COUNT(*) AS cnt FROM (SELECT email FROM customers WHERE email IS NOT NULL GROUP BY email HAVING COUNT(*) > 1);` |
| `TC_CUSTOMERS_015` | `customers` | `primary_key_uniqueness_check` | `SELECT COUNT(*) AS cnt FROM (SELECT customer_id FROM customers GROUP BY customer_id HAVING COUNT(*) > 1) t;` |

## Unconverted / Degraded Features

- PRIMARY KEY constraint (customer_id) is syntactically preserved but not enforced by Snowflake - metadata-only, allowing duplicate/null PK values at runtime.
- UNIQUE constraint (email) is syntactically preserved but not enforced by Snowflake - duplicate emails can be inserted.
- Auto-update semantics for updated_at: Oracle-style refresh on UPDATE is unavailable; DEFAULT CURRENT_TIMESTAMP() only fires on INSERT.

## Manual Review Items

- Verify that application/ETL logic enforces customer_id primary-key uniqueness and non-nullness, since Snowflake will not enforce PRIMARY KEY. Consider adding a data-quality check or dedup/merge logic.
- Verify email uniqueness is enforced at the application or pipeline layer; Snowflake will not reject duplicate emails despite the UNIQUE clause.
- Implement an explicit mechanism (application update, MERGE, or stream+task) to refresh updated_at on row modification, because Snowflake has no ON UPDATE trigger equivalent.
- Confirm TIMESTAMP_NTZ is the desired mapping for created_at/updated_at; if the source Oracle TIMESTAMP carried session time-zone semantics, evaluate TIMESTAMP_LTZ/TIMESTAMP_TZ instead.
- Validate that INT to NUMBER(38,0) implicit mapping for customer_id is acceptable for downstream integrations expecting a bounded integer type.
- Reconcile unit tests TC_CUSTOMERS (PK/unique/NOT-NULL enforcement tests): since PK/UNIQUE are not enforced in Snowflake, enforcement-based tests may need to be reframed as data-level uniqueness checks rather than constraint-violation assertions.
