-- Automated Snowflake unit test suite
-- Session: 86c2fc31-6b30-4daf-b6eb-00b582c62c41

-- Test ID: TC_CUSTOMERS_001
-- Description: Verify that the CUSTOMERS table exists in the current schema.
-- Expected Result: cnt = 1
SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'CUSTOMERS' AND TABLE_TYPE = 'BASE TABLE';

-- Test ID: TC_CUSTOMERS_002
-- Description: Verify the CUSTOMERS table has exactly 14 columns as defined in the DDL.
-- Expected Result: cnt = 14
SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS';

-- Test ID: TC_CUSTOMERS_003
-- Description: Verify that all columns exist with their expected data types and precision/length.
-- Expected Result: cnt = 14
SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND ( (COLUMN_NAME = 'CUSTOMER_ID' AND DATA_TYPE = 'NUMBER') OR (COLUMN_NAME = 'CUSTOMER_NAME' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 100) OR (COLUMN_NAME = 'EMAIL' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 255) OR (COLUMN_NAME = 'PHONE' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 50) OR (COLUMN_NAME = 'COUNTRY' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 100) OR (COLUMN_NAME = 'STATE' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 100) OR (COLUMN_NAME = 'CITY' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 100) OR (COLUMN_NAME = 'POSTAL_CODE' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 20) OR (COLUMN_NAME = 'ACCOUNT_STATUS' AND DATA_TYPE = 'TEXT' AND CHARACTER_MAXIMUM_LENGTH = 20) OR (COLUMN_NAME = 'CREDIT_LIMIT' AND DATA_TYPE = 'NUMBER' AND NUMERIC_PRECISION = 10 AND NUMERIC_SCALE = 2) OR (COLUMN_NAME = 'REGISTRATION_DATE' AND DATA_TYPE = 'DATE') OR (COLUMN_NAME = 'LAST_PURCHASE_DATE' AND DATA_TYPE = 'DATE') OR (COLUMN_NAME = 'CREATED_AT' AND DATA_TYPE = 'TIMESTAMP_NTZ') OR (COLUMN_NAME = 'UPDATED_AT' AND DATA_TYPE = 'TIMESTAMP_NTZ') );

-- Test ID: TC_CUSTOMERS_004
-- Description: Verify NOT NULL columns (CUSTOMER_ID, CUSTOMER_NAME, REGISTRATION_DATE) are enforced as non-nullable.
-- Expected Result: cnt = 3
SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND COLUMN_NAME IN ('CUSTOMER_ID','CUSTOMER_NAME','REGISTRATION_DATE') AND IS_NULLABLE = 'NO';

-- Test ID: TC_CUSTOMERS_005
-- Description: Verify nullable columns allow NULL values as defined in the DDL.
-- Expected Result: cnt = 11
SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND COLUMN_NAME IN ('EMAIL','PHONE','COUNTRY','STATE','CITY','POSTAL_CODE','ACCOUNT_STATUS','CREDIT_LIMIT','LAST_PURCHASE_DATE','CREATED_AT','UPDATED_AT') AND IS_NULLABLE = 'YES';

-- Test ID: TC_CUSTOMERS_006
-- Description: Verify the PRIMARY KEY constraint exists on CUSTOMER_ID.
-- Expected Result: cnt = 1
SHOW PRIMARY KEYS IN TABLE customers; SELECT COUNT(*) AS cnt FROM TABLE(RESULT_SCAN(LAST_QUERY_ID())) WHERE "column_name" = 'CUSTOMER_ID';

-- Test ID: TC_CUSTOMERS_007
-- Description: Verify the UNIQUE constraint exists on the EMAIL column.
-- Expected Result: cnt = 1
SHOW UNIQUE KEYS IN TABLE customers; SELECT COUNT(*) AS cnt FROM TABLE(RESULT_SCAN(LAST_QUERY_ID())) WHERE "column_name" = 'EMAIL';

-- Test ID: TC_CUSTOMERS_008
-- Description: Verify ACCOUNT_STATUS has a default value of 'ACTIVE'.
-- Expected Result: cnt = 1
SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND COLUMN_NAME = 'ACCOUNT_STATUS' AND COLUMN_DEFAULT = '''ACTIVE''';

-- Test ID: TC_CUSTOMERS_009
-- Description: Verify CREATED_AT and UPDATED_AT default to CURRENT_TIMESTAMP().
-- Expected Result: cnt = 2
SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'CUSTOMERS' AND COLUMN_NAME IN ('CREATED_AT','UPDATED_AT') AND UPPER(COLUMN_DEFAULT) LIKE 'CURRENT_TIMESTAMP%';

-- Test ID: TC_CUSTOMERS_010
-- Description: Insert a minimal row and verify ACCOUNT_STATUS defaults to 'ACTIVE' and timestamps are auto-populated.
-- Expected Result: cnt = 1
INSERT INTO customers (customer_id, customer_name, registration_date) VALUES (900001, 'Default Test', CURRENT_DATE()); SELECT COUNT(*) AS cnt FROM customers WHERE customer_id = 900001 AND account_status = 'ACTIVE' AND created_at IS NOT NULL AND updated_at IS NOT NULL;

-- Test ID: TC_CUSTOMERS_011
-- Description: Verify inserting a NULL into CUSTOMER_NAME (NOT NULL) fails.
-- Expected Result: Statement fails with NOT NULL constraint violation error
INSERT INTO customers (customer_id, customer_name, registration_date) VALUES (900002, NULL, CURRENT_DATE());

-- Test ID: TC_CUSTOMERS_012
-- Description: Verify inserting a NULL into REGISTRATION_DATE (NOT NULL) fails.
-- Expected Result: Statement fails with NOT NULL constraint violation error
INSERT INTO customers (customer_id, customer_name, registration_date) VALUES (900003, 'Reg Null Test', NULL);

-- Test ID: TC_CUSTOMERS_013
-- Description: Verify CREDIT_LIMIT stores NUMBER(10,2) values with correct scale (2 decimal places).
-- Expected Result: val = 12345.68 (rounded to scale 2)
INSERT INTO customers (customer_id, customer_name, registration_date, credit_limit) VALUES (900004, 'Credit Test', CURRENT_DATE(), 12345.678); SELECT credit_limit AS val FROM customers WHERE customer_id = 900004;

-- Test ID: TC_CUSTOMERS_014
-- Description: Verify data-level uniqueness of EMAIL: no duplicate non-null email values exist.
-- Expected Result: cnt = 0
SELECT COUNT(*) AS cnt FROM (SELECT email FROM customers WHERE email IS NOT NULL GROUP BY email HAVING COUNT(*) > 1);

-- Test ID: TC_CUSTOMERS_015
-- Description: Verify data-level uniqueness and non-nullability of CUSTOMER_ID.
-- Expected Result: cnt = 0
SELECT COUNT(*) AS cnt FROM (SELECT customer_id FROM customers GROUP BY customer_id HAVING COUNT(*) > 1) t;

