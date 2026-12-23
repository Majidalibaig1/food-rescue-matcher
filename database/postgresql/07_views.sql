-- 07 · Views used by the application

CREATE VIEW v_requests AS
SELECT r.request_id, r.org_id, o.name AS organization, o.type AS organization_type, o.address,
       o.lat, o.lon, r.description, r.quantity_needed, r.quantity_fulfilled,
       r.quantity_needed - r.quantity_fulfilled AS quantity_remaining,
       r.unit, lower(r.pickup_window) AS window_start, upper(r.pickup_window) AS window_end,
       r.max_distance_km::float8 AS max_distance_km, r.urgency, r.status,
       ARRAY(SELECT category_code FROM request_categories c
             WHERE c.request_id = r.request_id ORDER BY 1) AS categories,
       ARRAY(SELECT diet_code FROM request_required_diets q
             WHERE q.request_id = r.request_id ORDER BY 1) AS required_diets,
       ARRAY(SELECT allergen_code FROM request_excluded_allergens x
             WHERE x.request_id = r.request_id ORDER BY 1) AS excluded_allergens
FROM requests r JOIN organizations o USING (org_id);

CREATE VIEW v_donations AS
SELECT d.donation_id, d.food_document_id, d.title, d.category_code, d.quantity_total,
       d.quantity_available, d.unit, lower(d.pickup_window) AS window_start,
       upper(d.pickup_window) AS window_end, d.lat, d.lon, d.allergens_confirmed, d.status,
       d.created_at, n.name AS donor, n.type AS donor_type, n.address,
       ARRAY(SELECT diet_code FROM donation_diets t
             WHERE t.donation_id = d.donation_id ORDER BY 1) AS diets,
       ARRAY(SELECT allergen_code FROM donation_allergens a
             WHERE a.donation_id = d.donation_id ORDER BY 1) AS allergens
FROM donations d JOIN donors n USING (donor_id);

CREATE VIEW v_reservations AS
SELECT s.reservation_id, s.donation_id, s.request_id, s.quantity, d.unit,
       s.match_score::float8 AS match_score, s.distance_km::float8 AS distance_km,
       s.status, s.pickup_code, s.reserved_at, s.closed_at,
       d.title, n.name AS donor, o.name AS organization
FROM reservations s
JOIN donations d USING (donation_id)
JOIN donors n USING (donor_id)
JOIN requests r USING (request_id)
JOIN organizations o ON o.org_id = r.org_id;

-- Window function: rank organizations by reservations received
CREATE VIEW v_organization_impact AS
SELECT o.org_id, o.name AS organization,
       count(s.reservation_id) AS reservations,
       coalesce(sum(s.quantity) FILTER (WHERE d.unit = 'meals'), 0)::integer AS meals,
       rank() OVER (ORDER BY count(s.reservation_id) DESC) AS position
FROM organizations o
LEFT JOIN requests r USING (org_id)
LEFT JOIN reservations s ON s.request_id = r.request_id AND s.status <> 'cancelled'
LEFT JOIN donations d ON d.donation_id = s.donation_id
GROUP BY o.org_id, o.name;
