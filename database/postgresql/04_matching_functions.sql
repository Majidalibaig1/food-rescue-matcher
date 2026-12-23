-- 04 · Constraint-based matching
-- check_match() is the only place the matching rules live. The match list, the
-- "why not?" table and the reservation transaction all call it.

CREATE FUNCTION check_match(p_donation_id bigint, p_request_id bigint)
RETURNS TABLE (
    distance_km     numeric,
    overlap_minutes integer,
    category_ok     boolean,
    unit_ok         boolean,
    diet_ok         boolean,
    allergen_ok     boolean,
    distance_ok     boolean,
    window_ok       boolean,
    stock_ok        boolean,
    eligible        boolean,
    rule_score      numeric
)
LANGUAGE sql STABLE AS $$
WITH pair AS (
    SELECT d.donation_id, d.category_code, d.quantity_available, d.allergens_confirmed,
           d.unit AS d_unit, d.status AS d_status,
           r.request_id, r.unit AS r_unit, r.status AS r_status, r.urgency,
           r.max_distance_km::float8 AS max_km,
           r.quantity_needed - r.quantity_fulfilled AS remaining,
           earth_distance(ll_to_earth(d.lat, d.lon), ll_to_earth(o.lat, o.lon)) / 1000 AS km,
           -- shared pickup time that is still in the future
           d.pickup_window * r.pickup_window * tstzrange(now(), NULL) AS shared
    FROM donations d
    JOIN requests r ON r.request_id = p_request_id
    JOIN organizations o USING (org_id)
    WHERE d.donation_id = p_donation_id
), measured AS (
    SELECT p.*,
           CASE WHEN isempty(shared) THEN 0
                ELSE floor(extract(epoch FROM upper(shared) - lower(shared)) / 60)::integer
           END AS minutes
    FROM pair p
), checked AS (
    SELECT m.*,
           EXISTS (SELECT 1 FROM request_categories c
                   WHERE c.request_id = m.request_id AND c.category_code = m.category_code) AS c_category,
           d_unit = r_unit AS c_unit,
           -- relational division: no required diet is missing from the donation
           NOT EXISTS (SELECT diet_code FROM request_required_diets WHERE request_id = m.request_id
                       EXCEPT
                       SELECT diet_code FROM donation_diets WHERE donation_id = m.donation_id) AS c_diet,
           -- allergen-sensitive requests also need a list confirmed by a person
           NOT EXISTS (SELECT 1 FROM request_excluded_allergens x
                       WHERE x.request_id = m.request_id
                         AND (NOT m.allergens_confirmed
                              OR EXISTS (SELECT 1 FROM donation_allergens a
                                         WHERE a.donation_id = m.donation_id
                                           AND a.allergen_code = x.allergen_code))) AS c_allergen,
           km <= max_km AS c_distance,
           minutes >= 30 AS c_window,
           d_status = 'available' AND r_status = 'open'
               AND quantity_available > 0 AND remaining > 0 AS c_stock
    FROM measured m
)
SELECT round(km::numeric, 2), minutes,
       c_category, c_unit, c_diet, c_allergen, c_distance, c_window, c_stock,
       c_category AND c_unit AND c_diet AND c_allergen AND c_distance AND c_window AND c_stock,
       -- distance 30 · quantity used 30 · urgency 25 · shared time 15
       round((30 * greatest(0, 1 - km / max_km)
            + 30 * greatest(0, least(quantity_available, remaining))::float8 / greatest(quantity_available, 1)
            + 25 * urgency / 5.0
            + 15 * least(minutes, 120) / 120.0)::numeric, 2)
FROM checked
$$;

-- Fast path: GiST indexes remove far-away and non-overlapping requests first,
-- then check_match() applies the exact rules to what is left.
CREATE FUNCTION find_matches(p_donation_id bigint, p_limit integer DEFAULT 10)
RETURNS TABLE (request_id bigint, distance_km numeric, overlap_minutes integer, rule_score numeric)
LANGUAGE sql STABLE AS $$
SELECT r.request_id, m.distance_km, m.overlap_minutes, m.rule_score
FROM donations d
JOIN organizations o
  ON earth_box(ll_to_earth(d.lat, d.lon), 50000) @> ll_to_earth(o.lat, o.lon)
JOIN requests r
  ON r.org_id = o.org_id AND r.status = 'open' AND r.pickup_window && d.pickup_window
CROSS JOIN LATERAL check_match(d.donation_id, r.request_id) m
WHERE d.donation_id = p_donation_id AND m.eligible
ORDER BY m.rule_score DESC, m.distance_km, r.request_id
LIMIT p_limit
$$;
