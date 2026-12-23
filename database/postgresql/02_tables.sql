-- 02 · Tables (third normal form)

-- Lookup tables ------------------------------------------------------------
CREATE TABLE food_categories (
    category_code text PRIMARY KEY,
    label         text NOT NULL UNIQUE
);
CREATE TABLE dietary_tags (
    diet_code text PRIMARY KEY,
    label     text NOT NULL UNIQUE
);
CREATE TABLE allergens (
    allergen_code text PRIMARY KEY,
    label         text NOT NULL UNIQUE
);

-- Parties ------------------------------------------------------------------
CREATE TABLE donors (
    donor_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name       text NOT NULL CHECK (btrim(name) <> ''),
    type       donor_type NOT NULL,
    email      text NOT NULL UNIQUE,
    address    text NOT NULL,
    lat        latitude  NOT NULL,
    lon        longitude NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE organizations (
    org_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name       text NOT NULL CHECK (btrim(name) <> ''),
    type       organization_type NOT NULL,
    email      text NOT NULL UNIQUE,
    address    text NOT NULL,
    lat        latitude  NOT NULL,
    lon        longitude NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Demand -------------------------------------------------------------------
CREATE TABLE requests (
    request_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    org_id             bigint NOT NULL REFERENCES organizations ON DELETE CASCADE,
    description        text NOT NULL CHECK (btrim(description) <> ''),
    quantity_needed    integer NOT NULL CHECK (quantity_needed > 0),
    quantity_fulfilled integer NOT NULL DEFAULT 0,
    unit               quantity_unit NOT NULL,
    pickup_window      tstzrange NOT NULL,
    max_distance_km    numeric(5,2) NOT NULL DEFAULT 10
                       CHECK (max_distance_km > 0 AND max_distance_km <= 50),
    urgency            smallint NOT NULL DEFAULT 3 CHECK (urgency BETWEEN 1 AND 5),
    status             request_status NOT NULL DEFAULT 'open',
    created_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT request_not_overfilled CHECK (quantity_fulfilled BETWEEN 0 AND quantity_needed),
    CONSTRAINT request_window_bounded CHECK (
        NOT isempty(pickup_window) AND NOT lower_inf(pickup_window) AND NOT upper_inf(pickup_window))
);
CREATE TABLE request_categories (          -- categories the organization accepts
    request_id    bigint REFERENCES requests ON DELETE CASCADE,
    category_code text   REFERENCES food_categories,
    PRIMARY KEY (request_id, category_code)
);
CREATE TABLE request_required_diets (      -- food must satisfy ALL of these
    request_id bigint REFERENCES requests ON DELETE CASCADE,
    diet_code  text   REFERENCES dietary_tags,
    PRIMARY KEY (request_id, diet_code)
);
CREATE TABLE request_excluded_allergens (  -- food must contain NONE of these
    request_id    bigint REFERENCES requests ON DELETE CASCADE,
    allergen_code text   REFERENCES allergens,
    PRIMARY KEY (request_id, allergen_code)
);

-- Supply -------------------------------------------------------------------
CREATE TABLE donations (
    donation_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    donor_id            bigint NOT NULL REFERENCES donors ON DELETE RESTRICT,
    food_document_id    char(24) NOT NULL UNIQUE     -- MongoDB food_items._id
                        CHECK (food_document_id ~ '^[0-9a-f]{24}$'),
    title               text NOT NULL CHECK (btrim(title) <> ''),
    category_code       text NOT NULL REFERENCES food_categories,
    quantity_total      integer NOT NULL CHECK (quantity_total > 0),
    quantity_available  integer NOT NULL,
    unit                quantity_unit NOT NULL,
    pickup_window       tstzrange NOT NULL,
    lat                 latitude  NOT NULL,
    lon                 longitude NOT NULL,
    allergens_confirmed boolean NOT NULL DEFAULT false,  -- a person checked the list
    status              donation_status NOT NULL DEFAULT 'available',
    version             integer NOT NULL DEFAULT 1,      -- orders updates sent to MongoDB
    created_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT donation_never_oversold CHECK (quantity_available BETWEEN 0 AND quantity_total),
    CONSTRAINT donation_window_bounded CHECK (
        NOT isempty(pickup_window) AND NOT lower_inf(pickup_window) AND NOT upper_inf(pickup_window))
);
CREATE TABLE donation_diets (
    donation_id bigint REFERENCES donations ON DELETE CASCADE,
    diet_code   text   REFERENCES dietary_tags,
    PRIMARY KEY (donation_id, diet_code)
);
CREATE TABLE donation_allergens (
    donation_id   bigint REFERENCES donations ON DELETE CASCADE,
    allergen_code text   REFERENCES allergens,
    PRIMARY KEY (donation_id, allergen_code)
);

-- Matching record ----------------------------------------------------------
CREATE TABLE reservations (
    reservation_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    donation_id     bigint NOT NULL REFERENCES donations ON DELETE RESTRICT,
    request_id      bigint NOT NULL REFERENCES requests  ON DELETE RESTRICT,
    quantity        integer NOT NULL CHECK (quantity > 0),
    match_score     numeric(5,2) NOT NULL CHECK (match_score BETWEEN 0 AND 100),
    distance_km     numeric(6,2) NOT NULL,
    status          reservation_status NOT NULL DEFAULT 'reserved',
    pickup_code     char(6) NOT NULL,
    idempotency_key uuid NOT NULL UNIQUE,     -- a repeated click cannot reserve twice
    reserved_at     timestamptz NOT NULL DEFAULT now(),
    closed_at       timestamptz,
    CONSTRAINT closed_when_finished CHECK ((status = 'reserved') = (closed_at IS NULL))
);

-- Infrastructure -----------------------------------------------------------
CREATE TABLE audit_log (
    audit_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_name text NOT NULL,
    row_id     bigint NOT NULL,
    action     text NOT NULL,
    old_data   jsonb,
    new_data   jsonb,
    changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE outbox_events (                  -- transactional outbox: PostgreSQL -> MongoDB
    event_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    donation_id  bigint NOT NULL REFERENCES donations ON DELETE CASCADE,
    payload      jsonb NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz
);
CREATE TABLE concurrency_lab (                -- scratch table for the locking demonstration
    lab_id    uuid PRIMARY KEY,
    available integer NOT NULL,               -- deliberately has no CHECK constraint
    sold      integer NOT NULL DEFAULT 0
);
