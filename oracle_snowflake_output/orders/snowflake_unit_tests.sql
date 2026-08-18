-- Automated Snowflake unit test suite
-- Session: e44f536a-2e9f-43ed-a7f8-7ccc8e99dc18

-- Test ID: TEST_ORDERS_001
-- Description: Verify that the ORDERS table exists in the current schema.
-- Expected Result: obj_count = 1
SELECT COUNT(*) AS obj_count FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'ORDERS' AND TABLE_TYPE = 'BASE TABLE';

-- Test ID: TEST_ORDERS_002
-- Description: Verify that all expected columns (order_id, customer_id, order_date, total_amount, status) exist in the ORDERS table.
-- Expected Result: col_count = 5
SELECT COUNT(*) AS col_count FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'ORDERS' AND COLUMN_NAME IN ('ORDER_ID','CUSTOMER_ID','ORDER_DATE','TOTAL_AMOUNT','STATUS');

-- Test ID: TEST_ORDERS_003
-- Description: Verify ORDER_ID and CUSTOMER_ID are NUMBER/INT, ORDER_DATE is DATE, TOTAL_AMOUNT is DECIMAL(10,2), and STATUS is VARCHAR(20).
-- Expected Result: mismatch_count = 0
SELECT COUNT(*) AS mismatch_count FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'ORDERS' AND NOT ( (COLUMN_NAME='ORDER_ID' AND DATA_TYPE='NUMBER') OR (COLUMN_NAME='CUSTOMER_ID' AND DATA_TYPE='NUMBER') OR (COLUMN_NAME='ORDER_DATE' AND DATA_TYPE='DATE') OR (COLUMN_NAME='TOTAL_AMOUNT' AND DATA_TYPE='NUMBER' AND NUMERIC_PRECISION=10 AND NUMERIC_SCALE=2) OR (COLUMN_NAME='STATUS' AND DATA_TYPE='TEXT' AND CHARACTER_MAXIMUM_LENGTH=20) );

-- Test ID: TEST_ORDERS_004
-- Description: Verify that ORDER_DATE, TOTAL_AMOUNT, and STATUS columns are defined as NOT NULL.
-- Expected Result: nullable_required = 0
SELECT COUNT(*) AS nullable_required FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'ORDERS' AND COLUMN_NAME IN ('ORDER_DATE','TOTAL_AMOUNT','STATUS') AND IS_NULLABLE = 'YES';

-- Test ID: TEST_ORDERS_005
-- Description: Verify that a PRIMARY KEY constraint exists on the ORDER_ID column of the ORDERS table.
-- Expected Result: One row returned with column_name = ORDER_ID
SHOW PRIMARY KEYS IN TABLE orders;

-- Test ID: TEST_ORDERS_006
-- Description: Verify that a FOREIGN KEY constraint exists on CUSTOMER_ID referencing customers(customer_id).
-- Expected Result: One row returned with fk_column_name = CUSTOMER_ID and pk_table_name = CUSTOMERS
SHOW IMPORTED KEYS IN TABLE orders;

-- Test ID: TEST_ORDERS_007
-- Description: Verify that ORDER_ID contains no duplicate values (logical PK enforcement, since Snowflake does not enforce PK).
-- Expected Result: dup_count = 0
SELECT COUNT(*) AS dup_count FROM (SELECT order_id FROM orders GROUP BY order_id HAVING COUNT(*) > 1);

-- Test ID: TEST_ORDERS_008
-- Description: Verify that ORDER_ID has no NULL values, as required by primary key semantics.
-- Expected Result: null_pk_count = 0
SELECT COUNT(*) AS null_pk_count FROM orders WHERE order_id IS NULL;

-- Test ID: TEST_ORDERS_009
-- Description: Verify that no rows violate NOT NULL constraints on ORDER_DATE, TOTAL_AMOUNT, or STATUS.
-- Expected Result: violation_count = 0
SELECT COUNT(*) AS violation_count FROM orders WHERE order_date IS NULL OR total_amount IS NULL OR status IS NULL;

-- Test ID: TEST_ORDERS_010
-- Description: Verify that every non-null CUSTOMER_ID in ORDERS has a matching CUSTOMER_ID in the CUSTOMERS table (orphan check).
-- Expected Result: orphan_count = 0
SELECT COUNT(*) AS orphan_count FROM orders o LEFT JOIN customers c ON o.customer_id = c.customer_id WHERE o.customer_id IS NOT NULL AND c.customer_id IS NULL;

-- Test ID: TEST_ORDERS_011
-- Description: Verify a valid row can be inserted and retrieved successfully, confirming column definitions accept correct data.
-- Expected Result: inserted = 1
INSERT INTO orders (order_id, customer_id, order_date, total_amount, status) SELECT 999001, NULL, CURRENT_DATE(), 123.45, 'NEW'; SELECT COUNT(*) AS inserted FROM orders WHERE order_id = 999001; DELETE FROM orders WHERE order_id = 999001;

-- Test ID: TEST_ORDERS_012
-- Description: Verify that inserting a row with NULL in a NOT NULL column (status) is rejected by Snowflake.
-- Expected Result: Statement fails with NOT NULL violation error (NULL result in a non-nullable column)
INSERT INTO orders (order_id, customer_id, order_date, total_amount, status) SELECT 999002, NULL, CURRENT_DATE(), 50.00, NULL;

-- Test ID: TEST_ORDERS_013
-- Description: Verify TOTAL_AMOUNT enforces scale of 2 and does not contain values exceeding defined precision/scale bounds.
-- Expected Result: out_of_bounds = 0
SELECT COUNT(*) AS out_of_bounds FROM orders WHERE ABS(total_amount) >= 100000000;

