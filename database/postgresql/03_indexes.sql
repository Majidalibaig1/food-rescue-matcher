-- 03 · Indexes. Each one serves a named query.

-- Geospatial: organizations near a donation (find_matches)
CREATE INDEX idx_organizations_geo ON organizations USING gist (ll_to_earth(lat, lon));

-- Time ranges: requests whose window overlaps the donation (find_matches)
CREATE INDEX idx_requests_window ON requests USING gist (pickup_window) WHERE status = 'open';
CREATE INDEX idx_requests_org    ON requests (org_id) WHERE status = 'open';

-- Donation list, newest first
CREATE INDEX idx_donations_status ON donations (status, created_at DESC);
CREATE INDEX idx_donations_donor  ON donations (donor_id);

-- At most one active reservation for the same donation and request
CREATE UNIQUE INDEX uq_active_reservation ON reservations (donation_id, request_id)
    WHERE status = 'reserved';
CREATE INDEX idx_reservations_request ON reservations (request_id);

CREATE INDEX idx_audit_row      ON audit_log (table_name, row_id, audit_id);
CREATE INDEX idx_outbox_pending ON outbox_events (event_id) WHERE processed_at IS NULL;
