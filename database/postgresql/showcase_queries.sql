-- Queries to show in class. Run them in pgAdmin or psql against food_rescue
-- (connection details are in the .env file).

-- 1. Matches for the newest donation
SELECT r.organization, m.*
FROM find_matches((SELECT max(donation_id) FROM donations)) m
JOIN v_requests r USING (request_id);

-- 2. Why did the other requests not match?
SELECT r.organization, m.*
FROM v_requests r
CROSS JOIN LATERAL check_match((SELECT max(donation_id) FROM donations), r.request_id) m
WHERE r.status = 'open' AND NOT m.eligible;

-- 3. Query plan of the geospatial filter (look for idx_organizations_geo;
--    with few rows PostgreSQL may rightly prefer a sequential scan)
EXPLAIN (ANALYZE, BUFFERS)
SELECT name FROM organizations
WHERE earth_box(ll_to_earth(31.5204, 74.3587), 5000) @> ll_to_earth(lat, lon);

-- 4. Window function: ranking of organizations
SELECT * FROM v_organization_impact ORDER BY position, organization;

-- 5. Audit trail of donation changes
SELECT row_id AS donation_id, action,
       old_data ->> 'quantity_available' AS before,
       new_data ->> 'quantity_available' AS after,
       changed_at
FROM audit_log WHERE table_name = 'donations' ORDER BY audit_id DESC LIMIT 10;

-- 6. The database refuses to oversell even if the application has a bug
UPDATE donations SET quantity_available = -1
WHERE donation_id = (SELECT max(donation_id) FROM donations);     -- must fail

-- 7. Row locking by hand: open two query windows
--    Window A:  BEGIN; SELECT * FROM donations WHERE donation_id = 1 FOR UPDATE;
--    Window B:  SELECT * FROM donations WHERE donation_id = 1 FOR UPDATE;  -- waits
--    Window A:  COMMIT;                                                    -- B continues
