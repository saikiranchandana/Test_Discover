-- =============================================================================
-- SAMPLE ORACLE INPUT SCRIPT (ENTERPRISE DATAWAREHOUSE MIGRATION CANDIDATE)
-- =============================================================================
-- Target Source: Oracle 19c Database
-- Target Destination: Snowflake Data Cloud
-- Features: Sequences, Oracle Data Types, Legacy (+) Joins, NVL, DECODE, SYSDATE,
--           ROWNUM, PL/SQL Procedures, Views, and Constraints.
-- =============================================================================

-- 1. SEQUENCES
CREATE SEQUENCE emp_seq
    START WITH 1000
    INCREMENT BY 1
    NOCACHE
    NOCYCLE;

CREATE SEQUENCE dept_seq
    START WITH 100
    INCREMENT BY 10
    NOCACHE;

-- 2. TABLES
-- Department Dimension
CREATE TABLE departments (
    department_id   NUMBER(5, 0) NOT NULL,
    department_name VARCHAR2(50) NOT NULL,
    location        VARCHAR2(100) DEFAULT 'HEADQUARTERS',
    created_date    DATE DEFAULT SYSDATE NOT NULL,
    CONSTRAINT pk_departments PRIMARY KEY (department_id)
);

-- Employee Fact/Dimension
CREATE TABLE employees (
    emp_id          NUMBER(10, 0) NOT NULL,
    first_name      VARCHAR2(50) NOT NULL,
    last_name       VARCHAR2(50) NOT NULL,
    email           VARCHAR2(100),
    phone_number    VARCHAR2(20),
    hire_date       DATE DEFAULT SYSDATE NOT NULL,
    job_id          VARCHAR2(30) NOT NULL,
    salary          NUMBER(12, 2) NOT NULL,
    commission_pct  NUMBER(4, 2),
    manager_id      NUMBER(10, 0),
    department_id   NUMBER(5, 0),
    notes           CLOB,
    status_flag     CHAR(1) DEFAULT 'A',
    last_updated    TIMESTAMP DEFAULT SYSTIMESTAMP,
    CONSTRAINT pk_employees PRIMARY KEY (emp_id),
    CONSTRAINT fk_emp_dept FOREIGN KEY (department_id) REFERENCES departments(department_id)
);

-- Sales Orders Fact
CREATE TABLE sales_orders (
    order_id        NUMBER(12, 0) NOT NULL,
    emp_id          NUMBER(10, 0) NOT NULL,
    order_date      DATE DEFAULT SYSDATE NOT NULL,
    total_amount    NUMBER(15, 2) NOT NULL,
    discount_amount NUMBER(10, 2) DEFAULT 0.00,
    status          VARCHAR2(20) DEFAULT 'PENDING',
    CONSTRAINT pk_sales_orders PRIMARY KEY (order_id),
    CONSTRAINT fk_orders_emp FOREIGN KEY (emp_id) REFERENCES employees(emp_id)
);

-- 3. TRIGGERS (Auto-increment PK via sequence in Oracle)
CREATE OR REPLACE TRIGGER trg_employees_bi
BEFORE INSERT ON employees
FOR EACH ROW
BEGIN
    IF :new.emp_id IS NULL THEN
        SELECT emp_seq.NEXTVAL INTO :new.emp_id FROM dual;
    END IF;
END;
/

-- 4. SAMPLE DML DATA INSERTS
INSERT INTO departments (department_id, department_name, location, created_date)
VALUES (dept_seq.NEXTVAL, 'Executive', 'New York', SYSDATE);

INSERT INTO departments (department_id, department_name, location, created_date)
VALUES (dept_seq.NEXTVAL, 'Engineering', 'San Francisco', SYSDATE - 30);

INSERT INTO departments (department_id, department_name, location, created_date)
VALUES (dept_seq.NEXTVAL, 'Sales', 'Chicago', ADD_MONTHS(SYSDATE, -6));

INSERT INTO employees (emp_id, first_name, last_name, email, phone_number, hire_date, job_id, salary, commission_pct, manager_id, department_id, notes, status_flag)
VALUES (1001, 'John', 'Doe', 'john.doe@company.com', '555-0100', SYSDATE - 365, 'ENG_MGR', 150000.00, NULL, NULL, 110, 'Lead Software Architect', 'A');

INSERT INTO employees (emp_id, first_name, last_name, email, phone_number, hire_date, job_id, salary, commission_pct, manager_id, department_id, notes, status_flag)
VALUES (1002, 'Jane', 'Smith', 'jane.smith@company.com', '555-0101', SYSDATE - 180, 'ENG_DEV', 110000.00, 0.05, 1001, 110, 'Senior Developer', 'A');

INSERT INTO employees (emp_id, first_name, last_name, email, phone_number, hire_date, job_id, salary, commission_pct, manager_id, department_id, notes, status_flag)
VALUES (1003, 'Robert', 'Johnson', 'robert.j@company.com', '555-0102', SYSDATE - 90, 'SALES_REP', 85000.00, 0.15, 1001, 120, 'Top performer in Q1', 'A');

INSERT INTO sales_orders (order_id, emp_id, order_date, total_amount, discount_amount, status)
VALUES (50001, 1003, SYSDATE - 10, 45000.00, 1500.00, 'COMPLETED');

INSERT INTO sales_orders (order_id, emp_id, order_date, total_amount, discount_amount, status)
VALUES (50002, 1002, SYSDATE - 5, 12000.00, 0.00, 'PENDING');

COMMIT;

-- 5. COMPLEX ORACLE VIEW WITH DECODE, NVL, (+) OUTER JOIN, AND ROWNUM
CREATE OR REPLACE VIEW vw_employee_sales_summary AS
SELECT 
    e.emp_id,
    e.first_name || ' ' || e.last_name AS full_name,
    NVL(e.email, 'NO_EMAIL_PROVIDED') AS contact_email,
    DECODE(e.status_flag, 'A', 'Active', 'I', 'Inactive', 'P', 'Pending', 'Unknown') AS status_description,
    NVL(d.department_name, 'Unassigned') AS department_name,
    NVL(SUM(so.total_amount), 0.00) AS total_sales_volume,
    NVL(COUNT(so.order_id), 0) AS total_orders_count,
    TRUNC(SYSDATE - e.hire_date) AS tenure_days,
    ADD_MONTHS(e.hire_date, 12) AS first_review_date
FROM employees e, departments d, sales_orders so
WHERE e.department_id = d.department_id(+)
  AND e.emp_id = so.emp_id(+)
  AND e.status_flag = 'A'
GROUP BY e.emp_id, e.first_name, e.last_name, e.email, e.status_flag, d.department_name, e.hire_date;

-- 6. ORACLE PL/SQL PROCEDURE FOR BONUS CALCULATION
CREATE OR REPLACE PROCEDURE sp_calculate_emp_bonus (
    p_emp_id IN NUMBER,
    p_bonus_multiplier IN NUMBER DEFAULT 1.10,
    p_calculated_bonus OUT NUMBER
)
AS
    v_salary NUMBER(12, 2);
    v_comm   NUMBER(4, 2);
BEGIN
    SELECT salary, NVL(commission_pct, 0.0)
    INTO v_salary, v_comm
    FROM employees
    WHERE emp_id = p_emp_id;

    p_calculated_bonus := (v_salary * (1 + v_comm)) * p_bonus_multiplier;

EXCEPTION
    WHEN NO_DATA_FOUND THEN
        p_calculated_bonus := 0;
    WHEN OTHERS THEN
        RAISE_APPLICATION_ERROR(-20001, 'Error calculating bonus for employee ' || p_emp_id);
END sp_calculate_emp_bonus;
/
