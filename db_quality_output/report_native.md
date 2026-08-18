# Native Database Data Quality Audit Report

- **Session ID**: `d44e519b-4963-4810-b8c3-b06c72a543a5`
- **Timestamp**: `2026-07-13 18:35:06`
- **Manager Approval Granted**: `False`

## 1. Quality Audit Summary Table

| Table | Total Rows | Null Violations | Range Violations | Format Violations | Duplicates | FK Violations | Status | Records Mutated |
|---|---|---|---|---|---|---|---|---|
| customers | 5000 | 0 | 0 | 10112 | 0 | 0 | 🔴 VIOLATIONS | 0 |
| transactions | 5000 | 0 | 0 | 0 | 0 | 0 | 🟢 CLEAN | 0 |

## 2. Generated Rules

### `customers` Rules
- **customer_id**: uniqueness (Param: None) | *customer_id is the primary key and must be unique across all rows*
- **email**: format_regex (Param: ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$) | *email must follow a valid email address format*
- **phone**: format_regex (Param: ^[0-9]{10}$) | *phone must be exactly 10 numeric digits*
- **account_status**: enum_whitelist (Param: ['active', 'inactive', 'suspended']) | *account_status must be one of the 3 allowed status values*
- **credit_limit**: min_value (Param: 0) | *credit_limit must be non-negative*
- **last_purchase_date**: custom_sql_check (Param: last_purchase_date >= registration_date) | *last purchase date must not occur before the registration date*

### `transactions` Rules
- **transaction_id**: uniqueness (Param: None) | *Primary key transaction_id must be unique across all 5000 rows*
- **amount**: custom_sql_check (Param: amount > 0) | *Transaction amount must be positive (observed min 51.12)*
- **transaction_status**: enum_whitelist (Param: ['SUCCESS', 'FAILED', 'PENDING']) | *Status must be one of the observed uppercase codes*
- **transaction_type**: enum_whitelist (Param: ['PAYMENT', 'REFUND', 'REVERSAL']) | *Transaction type must be one of the observed uppercase codes*
- **currency**: enum_whitelist (Param: ['USD', 'CAD', 'EUR', 'GBP']) | *Currency must be a valid 3-letter uppercase ISO code from observed set*
- **payment_method**: enum_whitelist (Param: ['Debit Card', 'Credit Card', 'Digital Wallet']) | *Payment method must match the Title Case observed values*

