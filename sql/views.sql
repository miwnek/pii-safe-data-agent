-- De-identified views in the `safe` dataset: the ONLY data the agent can query.
-- Placeholders {project} and {salt} are filled in by pii_agent/create_views.py.
--
-- Treatment per column (see README for the rationale):
--   direct identifiers (full_name, email, phone, address)  -> removed
--   customer_id, card_id                                    -> salted SHA-256 keys (pseudonymous, joinable)
--   card_number (PAN)                                       -> masked, last 4 digits only (PCI DSS)
--   date_of_birth                                           -> age band on the anchor date (quasi-identifier)
--   signup_date                                             -> signup month (quasi-identifier)
--   everything else                                         -> kept
-- Ages are computed on the dataset's anchor date (2026-11-30), not today, so results never drift.

CREATE OR REPLACE VIEW `{project}.safe.customers` AS
SELECT
  TO_HEX(SHA256(CONCAT('customer:', CAST(customer_id AS STRING), '{salt}'))) AS customer_key,
  CASE
    WHEN age < 25 THEN '18-24'
    WHEN age < 35 THEN '25-34'
    WHEN age < 45 THEN '35-44'
    WHEN age < 55 THEN '45-54'
    WHEN age < 65 THEN '55-64'
    ELSE '65+'
  END AS age_band,
  city,
  country,
  DATE_TRUNC(signup_date, MONTH) AS signup_month,
  segment
FROM (
  SELECT
    *,
    -- Exact age in whole years: subtract 1 if the birthday hasn't happened yet that year.
    DATE_DIFF(DATE '2026-11-30', date_of_birth, YEAR)
      - IF(FORMAT_DATE('%m%d', date_of_birth) > '1130', 1, 0) AS age
  FROM `{project}.raw.customers`
);

CREATE OR REPLACE VIEW `{project}.safe.cards` AS
SELECT
  TO_HEX(SHA256(CONCAT('card:', CAST(card_id AS STRING), '{salt}'))) AS card_key,
  TO_HEX(SHA256(CONCAT('customer:', CAST(customer_id AS STRING), '{salt}'))) AS customer_key,
  CONCAT('XXXX-XXXX-XXXX-', RIGHT(card_number, 4)) AS masked_pan,
  card_type,
  issued_date,
  status
FROM `{project}.raw.cards`;

CREATE OR REPLACE VIEW `{project}.safe.transactions` AS
SELECT
  txn_id,
  TO_HEX(SHA256(CONCAT('card:', CAST(card_id AS STRING), '{salt}'))) AS card_key,
  ts,
  amount,
  currency,
  merchant_name,
  merchant_category,
  status,
  is_flagged_fraud
FROM `{project}.raw.transactions`;
