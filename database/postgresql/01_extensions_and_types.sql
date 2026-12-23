-- 01 · Extensions and domain types
-- cube + earthdistance ship with every standard PostgreSQL installer and give
-- us great-circle distance with GiST index support.
CREATE EXTENSION IF NOT EXISTS cube;
CREATE EXTENSION IF NOT EXISTS earthdistance;

CREATE TYPE donor_type         AS ENUM ('event', 'bakery', 'restaurant', 'grocery', 'household');
CREATE TYPE organization_type  AS ENUM ('shelter', 'food_bank', 'community_kitchen', 'orphanage', 'school');
CREATE TYPE quantity_unit      AS ENUM ('meals', 'kg', 'items', 'litres');
CREATE TYPE donation_status    AS ENUM ('available', 'reserved', 'collected', 'expired', 'cancelled');
CREATE TYPE request_status     AS ENUM ('open', 'fulfilled', 'expired', 'cancelled');
CREATE TYPE reservation_status AS ENUM ('reserved', 'collected', 'cancelled');

-- Domains keep coordinate rules in one place.
CREATE DOMAIN latitude  AS double precision CHECK (VALUE BETWEEN -90  AND 90);
CREATE DOMAIN longitude AS double precision CHECK (VALUE BETWEEN -180 AND 180);
