-- 08 · Simulated reference and demand data (Lahore). All parties are fictional.
INSERT INTO food_categories VALUES
 ('prepared_meals','Prepared meals'), ('bakery','Bakery'), ('fruit_vegetables','Fruit & vegetables'),
 ('dairy','Dairy'), ('beverages','Beverages'), ('packaged','Packaged & dry goods'), ('desserts','Desserts & sweets');
INSERT INTO dietary_tags VALUES
 ('vegetarian','Vegetarian'), ('vegan','Vegan'), ('halal','Halal'), ('gluten_free','Gluten-free');
INSERT INTO allergens VALUES
 ('nuts','Nuts'), ('dairy','Dairy'), ('gluten','Gluten'), ('egg','Egg'), ('soy','Soy'), ('seafood','Seafood');

INSERT INTO donors (name, type, email, address, lat, lon) VALUES
 ('Gulberg Wedding Hall','event','events@donor.example','Main Boulevard, Gulberg',31.5102,74.3441),
 ('Sunrise Bakery','bakery','sunrise@donor.example','Model Town',31.4834,74.3230),
 ('Green Leaf Restaurant','restaurant','greenleaf@donor.example','DHA Phase 3',31.4776,74.3770),
 ('City Fresh Grocers','grocery','cityfresh@donor.example','Johar Town',31.4697,74.2728),
 ('Household on Mall Road','household','household@donor.example','Mall Road',31.5580,74.3260);

INSERT INTO organizations (name, type, email, address, lat, lon) VALUES
 ('Hope Shelter','shelter','hope@org.example','Garden Town',31.5010,74.3200),
 ('Roshni Community Kitchen','community_kitchen','roshni@org.example','Gulberg III',31.5060,74.3520),
 ('Little Stars Orphanage','orphanage','stars@org.example','Cantt',31.5200,74.3800),
 ('Lahore Food Bank','food_bank','foodbank@org.example','Township',31.4500,74.3060),
 ('Old City School Meals','school','school@org.example','Walled City',31.5830,74.3150),
 ('Riverside Relief','food_bank','riverside@org.example','Shahdara',31.6210,74.2820);

WITH demand (org, description, qty, unit, km, urgency, cats, diets, excluded) AS (VALUES
 ('Hope Shelter','Warm vegetarian meals for tonight''s shelter dinner',25,'meals',8,5,
    '{prepared_meals}'::text[],'{vegetarian}'::text[],'{}'::text[]),
 ('Roshni Community Kitchen','Halal cooked meals for the evening community table',40,'meals',6,3,
    '{prepared_meals}','{halal}','{}'),
 ('Little Stars Orphanage','Nut-free cooked dinners for children, vegetables welcome',15,'meals',7,4,
    '{prepared_meals}','{vegetarian}','{nuts}'),
 ('Lahore Food Bank','Bread, buns and other baked goods for morning parcels',60,'items',12,3,
    '{bakery,packaged}','{}','{}'),
 ('Lahore Food Bank','Fresh fruit and raw vegetables for family boxes',50,'kg',15,4,
    '{fruit_vegetables}','{}','{}'),
 ('Old City School Meals','Vegan lunches for pupils',30,'meals',12,2,
    '{prepared_meals}','{vegan}','{}'),
 ('Old City School Meals','Milk and juice for school breakfast',20,'litres',10,3,
    '{dairy,beverages}','{}','{}'),
 ('Riverside Relief','Vegetarian cooked food for families near the river',30,'meals',5,5,
    '{prepared_meals}','{vegetarian}','{}'),
 ('Hope Shelter','Sweets or cake for a birthday evening',20,'items',9,1,
    '{desserts,bakery}','{}','{}')
), inserted AS (
    INSERT INTO requests (org_id, description, quantity_needed, unit, pickup_window, max_distance_km, urgency)
    SELECT o.org_id, d.description, d.qty, d.unit::quantity_unit,
           tstzrange(now() - interval '1 hour', now() + interval '14 days'), d.km, d.urgency
    FROM demand d JOIN organizations o ON o.name = d.org
    RETURNING request_id, description
), c AS (
    INSERT INTO request_categories
    SELECT i.request_id, x FROM inserted i JOIN demand d USING (description), unnest(d.cats) x
), t AS (
    INSERT INTO request_required_diets
    SELECT i.request_id, x FROM inserted i JOIN demand d USING (description), unnest(d.diets) x
)
INSERT INTO request_excluded_allergens
SELECT i.request_id, x FROM inserted i JOIN demand d USING (description), unnest(d.excluded) x;
