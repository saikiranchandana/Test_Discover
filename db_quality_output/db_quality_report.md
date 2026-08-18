# PostgreSQL Enterprise Data Quality Audit Report

**Schema**: `public`
**Session ID**: `40fcc75b-bd8a-4792-b0e2-08f1d5d0a8e0`

## Discovered Tables Summary

| Table Name | Row Count | Columns Count |
| --- | --- | --- |
| `customers` | 5000 | 14 |
| `order_items` | 5000 | 10 |
| `orders` | 5000 | 16 |
| `products` | 5000 | 17 |
| `transactions` | 5000 | 17 |

## Data Quality Execution Assertions

| Rule ID | Table | Rule Type | Status | Violations | Exec Time (ms) |
| --- | --- | --- | --- | --- | --- |
| `RL_customers_customer_id_NOT_NULL` | `customers` | `customer` | **PASSED** | 0 | 88.9 |
| `RL_customers_customer_id_UNIQUE` | `customers` | `customer` | **PASSED** | 0 | 101.01 |
| `RL_customers_customer_name_NOT_NULL` | `customers` | `customer` | **PASSED** | 0 | 106.46 |
| `RL_customers_registration_date_NOT_NULL` | `customers` | `registration` | **PASSED** | 0 | 98.38 |
| `RL_order_items_order_item_id_NOT_NULL` | `order_items` | `items` | **PASSED** | 0 | 95.23 |
| `RL_order_items_order_item_id_UNIQUE` | `order_items` | `items` | **PASSED** | 0 | 93.78 |
| `RL_order_items_order_id_NOT_NULL` | `order_items` | `items` | **PASSED** | 0 | 114.88 |
| `RL_order_items_order_id_UNIQUE` | `order_items` | `items` | **FAILED** | 1817 | 108.77 |
| `RL_order_items_product_id_NOT_NULL` | `order_items` | `items` | **PASSED** | 0 | 94.24 |
| `RL_order_items_product_id_UNIQUE` | `order_items` | `items` | **FAILED** | 1837 | 87.9 |
| `RL_order_items_quantity_NOT_NULL` | `order_items` | `items` | **PASSED** | 0 | 155.23 |
| `RL_order_items_unit_price_NOT_NULL` | `order_items` | `items` | **PASSED** | 0 | 102.48 |
| `RL_order_items_line_total_NOT_NULL` | `order_items` | `items` | **PASSED** | 0 | 119.52 |
| `RL_orders_order_id_NOT_NULL` | `orders` | `order` | **PASSED** | 0 | 106.43 |
| `RL_orders_order_id_UNIQUE` | `orders` | `order` | **PASSED** | 0 | 195.15 |
| `RL_orders_customer_id_NOT_NULL` | `orders` | `customer` | **PASSED** | 0 | 410.78 |
| `RL_orders_customer_id_UNIQUE` | `orders` | `customer` | **FAILED** | 1858 | 846.85 |
| `RL_orders_order_date_NOT_NULL` | `orders` | `order` | **PASSED** | 0 | 420.5 |
| `RL_orders_order_status_NOT_NULL` | `orders` | `order` | **PASSED** | 0 | 141.82 |
| `RL_orders_total_amount_NOT_NULL` | `orders` | `total` | **PASSED** | 0 | 120.03 |
| `RL_products_product_id_NOT_NULL` | `products` | `product` | **PASSED** | 0 | 117.53 |
| `RL_products_product_id_UNIQUE` | `products` | `product` | **PASSED** | 0 | 102.98 |
| `RL_products_product_name_NOT_NULL` | `products` | `product` | **PASSED** | 0 | 101.17 |
| `RL_products_category_NOT_NULL` | `products` | `category` | **PASSED** | 0 | 97.55 |
| `RL_products_sku_NOT_NULL` | `products` | `sku` | **PASSED** | 0 | 93.8 |
| `RL_products_unit_price_NOT_NULL` | `products` | `unit` | **PASSED** | 0 | 89.92 |
| `RL_products_supplier_id_UNIQUE` | `products` | `supplier` | **FAILED** | 4899 | 93.45 |
| `RL_products_created_date_NOT_NULL` | `products` | `created` | **PASSED** | 0 | 98.71 |
| `RL_transactions_transaction_id_NOT_NULL` | `transactions` | `transaction` | **PASSED** | 0 | 96.85 |
| `RL_transactions_transaction_id_UNIQUE` | `transactions` | `transaction` | **PASSED** | 0 | 94.92 |
| `RL_transactions_order_id_NOT_NULL` | `transactions` | `order` | **PASSED** | 0 | 123.16 |
| `RL_transactions_order_id_UNIQUE` | `transactions` | `order` | **FAILED** | 1844 | 111.08 |
| `RL_transactions_customer_id_NOT_NULL` | `transactions` | `customer` | **PASSED** | 0 | 94.26 |
| `RL_transactions_customer_id_UNIQUE` | `transactions` | `customer` | **FAILED** | 1859 | 88.64 |
| `RL_transactions_transaction_date_NOT_NULL` | `transactions` | `transaction` | **PASSED** | 0 | 95.7 |
| `RL_transactions_transaction_type_NOT_NULL` | `transactions` | `transaction` | **PASSED** | 0 | 101.62 |
| `RL_transactions_amount_NOT_NULL` | `transactions` | `amount` | **PASSED** | 0 | 114.94 |
| `RL_transactions_transaction_status_NOT_NULL` | `transactions` | `transaction` | **PASSED** | 0 | 86.11 |
| `RL_transactions_merchant_id_UNIQUE` | `transactions` | `merchant` | **FAILED** | 1061 | 99.0 |

