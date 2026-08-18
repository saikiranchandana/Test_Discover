# Native Glossary Output

## customers.customer_id
- **Data Type**: `INT`
- **Business Term**: Customer Identifier
- **Sensitivity**: internal
- **Definition**: Unique system-generated integer that identifies a single customer record. Primary key of the customers table; NOT NULL and unique by definition.

## customers.customer_name
- **Data Type**: `VARCHAR(100)`
- **Business Term**: Customer Name
- **Sensitivity**: pii
- **Definition**: Full name of the customer, up to 100 characters. Required field (NOT NULL). Directly identifies an individual.

## customers.email
- **Data Type**: `VARCHAR(255)`
- **Business Term**: Email Address
- **Sensitivity**: pii
- **Definition**: Customer's email address, up to 255 characters. Optional (nullable) but must be unique across all customers when present.

## customers.phone
- **Data Type**: `VARCHAR(50)`
- **Business Term**: Phone Number
- **Sensitivity**: pii
- **Definition**: Customer's contact telephone number stored as text, up to 50 characters. Optional (nullable).

## customers.country
- **Data Type**: `VARCHAR(100)`
- **Business Term**: Country
- **Sensitivity**: pii
- **Definition**: Country associated with the customer's address, up to 100 characters. Optional (nullable). Part of the customer's mailing address.

## customers.state
- **Data Type**: `VARCHAR(100)`
- **Business Term**: State/Province
- **Sensitivity**: pii
- **Definition**: State or province of the customer's address, up to 100 characters. Optional (nullable). Part of the customer's mailing address.

## customers.city
- **Data Type**: `VARCHAR(100)`
- **Business Term**: City
- **Sensitivity**: pii
- **Definition**: City of the customer's address, up to 100 characters. Optional (nullable). Part of the customer's mailing address.

## customers.postal_code
- **Data Type**: `VARCHAR(20)`
- **Business Term**: Postal Code
- **Sensitivity**: pii
- **Definition**: Postal or ZIP code of the customer's address, up to 20 characters. Optional (nullable). Part of the customer's mailing address.

## customers.account_status
- **Data Type**: `VARCHAR(20)`
- **Business Term**: Account Status
- **Sensitivity**: internal
- **Definition**: Current status of the customer's account (e.g., ACTIVE), up to 20 characters. Optional (nullable) with a default value of 'ACTIVE'.

## customers.credit_limit
- **Data Type**: `DECIMAL(10, 2)`
- **Business Term**: Credit Limit
- **Sensitivity**: confidential
- **Definition**: Maximum credit amount extended to the customer, stored with two decimal places and up to 10 total digits. Optional (nullable).

## customers.registration_date
- **Data Type**: `DATE`
- **Business Term**: Registration Date
- **Sensitivity**: internal
- **Definition**: Calendar date on which the customer registered. Required field (NOT NULL).

## customers.last_purchase_date
- **Data Type**: `DATE`
- **Business Term**: Last Purchase Date
- **Sensitivity**: internal
- **Definition**: Calendar date of the customer's most recent purchase. Optional (nullable); null likely indicates no recorded purchase.

## customers.created_at
- **Data Type**: `TIMESTAMP`
- **Business Term**: Record Created Timestamp
- **Sensitivity**: internal
- **Definition**: Timestamp when the customer record was created. Optional (nullable) with a default of CURRENT_TIMESTAMP at insert time.

## customers.updated_at
- **Data Type**: `TIMESTAMP`
- **Business Term**: Record Updated Timestamp
- **Sensitivity**: internal
- **Definition**: Timestamp of the most recent update to the customer record. Optional (nullable) with a default of CURRENT_TIMESTAMP.

## orders.order_id
- **Data Type**: `INT`
- **Business Term**: Order Identifier
- **Sensitivity**: internal
- **Definition**: Unique integer identifier for each order record. Primary key of the orders table; NOT NULL. Serves as the canonical reference for an individual order.

## orders.customer_id
- **Data Type**: `INT`
- **Business Term**: Customer Identifier
- **Sensitivity**: internal
- **Definition**: Integer reference to the customer who placed the order. Foreign key referencing customers(customer_id); nullable, so an order may exist without an associated customer record.

## orders.order_date
- **Data Type**: `DATE`
- **Business Term**: Order Date
- **Sensitivity**: internal
- **Definition**: Calendar date on which the order was placed. Required field (NOT NULL).

## orders.total_amount
- **Data Type**: `DECIMAL(10, 2)`
- **Business Term**: Order Total Amount
- **Sensitivity**: confidential
- **Definition**: Monetary total value of the order, stored with up to 10 total digits and 2 decimal places. Required field (NOT NULL).

## orders.status
- **Data Type**: `VARCHAR(20)`
- **Business Term**: Order Status
- **Sensitivity**: internal
- **Definition**: Textual status of the order, up to 20 characters. Required field (NOT NULL).

