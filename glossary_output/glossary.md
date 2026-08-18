# Data Glossary

## customers

| Column | Type | Business Term | Definition | Sensitivity |
|---|---|---|---|---|
| customer_id | INT | Customer ID | Unique numeric identifier for each customer record. Primary key of the customers table; non-nullable. | internal |
| customer_name | VARCHAR(100) | Customer Name | Full name of the customer. Required (non-nullable) text field up to 100 characters. | pii |
| email | VARCHAR(255) | Email Address | Customer's email address. Optional text field up to 255 characters. | pii |
| phone | VARCHAR(50) | Phone Number | Customer's telephone contact number. Optional text field up to 50 characters. | pii |
| country | VARCHAR(100) | Country | Country associated with the customer, likely part of their address. Optional text field up to 100 characters. | internal |
| state | VARCHAR(100) | State/Province | State or province associated with the customer, likely part of their address. Optional text field up to 100 characters. | pii |
| city | VARCHAR(100) | City | City associated with the customer, likely part of their address. Optional text field up to 100 characters. | pii |
| postal_code | VARCHAR(20) | Postal Code | Postal or ZIP code associated with the customer's address. Optional text field up to 20 characters. | pii |
| account_status | VARCHAR(20) | Account Status | Status label describing the state of the customer's account. Optional text field up to 20 characters. | internal |
| credit_limit | DECIMAL(10, 2) | Credit Limit | Maximum credit amount extended to the customer, stored as a decimal with two fractional digits. Optional value. | confidential |
| registration_date | DATE | Registration Date | Date on which the customer registered. Required (non-nullable) date value. | internal |
| last_purchase_date | DATE | Last Purchase Date | Date of the customer's most recent purchase. Optional date value. | internal |
| created_at | TIMESTAMP | Record Created At | Timestamp indicating when the customer record was created. Optional value. | internal |
| updated_at | TIMESTAMP | Record Updated At | Timestamp indicating when the customer record was last modified. Optional value. | internal |

## orders

| Column | Type | Business Term | Definition | Sensitivity |
|---|---|---|---|---|
| order_id | INT | Order Identifier | Unique, non-nullable primary key that identifies each order record in the orders table. | internal |
| customer_id | INT | Customer Identifier | Nullable foreign key referencing customers(customer_id) that associates an order with the customer who placed it. | internal |
| order_date | DATE | Order Date | Non-nullable calendar date on which the order was placed. | internal |
| total_amount | DECIMAL(10, 2) | Order Total Amount | Non-nullable monetary value representing the total amount of the order, stored with two decimal places of precision. | confidential |
| status | VARCHAR(20) | Order Status | Non-nullable short text code indicating the current processing state of the order. | internal |
