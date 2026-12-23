-- 06 · Triggers: audit trail, outbox and a deferred integrity check

CREATE FUNCTION bump_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.version := OLD.version + 1;
    RETURN NEW;
END $$;
CREATE TRIGGER donations_version BEFORE UPDATE ON donations
    FOR EACH ROW EXECUTE FUNCTION bump_version();

-- Argument 0 is the name of the primary key column.
CREATE FUNCTION write_audit() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_old jsonb := CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) END;
    v_new jsonb := CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) END;
BEGIN
    INSERT INTO audit_log (table_name, row_id, action, old_data, new_data)
    VALUES (TG_TABLE_NAME, (coalesce(v_new, v_old) ->> TG_ARGV[0])::bigint, TG_OP, v_old, v_new);
    RETURN NULL;
END $$;
CREATE TRIGGER donations_audit AFTER INSERT OR UPDATE OR DELETE ON donations
    FOR EACH ROW EXECUTE FUNCTION write_audit('donation_id');
CREATE TRIGGER reservations_audit AFTER INSERT OR UPDATE OR DELETE ON reservations
    FOR EACH ROW EXECUTE FUNCTION write_audit('reservation_id');

-- The event commits or rolls back together with the donation change.
CREATE FUNCTION enqueue_donation_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO outbox_events (donation_id, payload)
    VALUES (NEW.donation_id, jsonb_build_object(
        'food_document_id', NEW.food_document_id,
        'status', NEW.status,
        'available', NEW.quantity_available,
        'version', NEW.version));
    RETURN NULL;
END $$;
CREATE TRIGGER donations_outbox AFTER INSERT OR UPDATE ON donations
    FOR EACH ROW EXECUTE FUNCTION enqueue_donation_event();

-- Checked at COMMIT: reserved + available must equal the original quantity.
CREATE FUNCTION assert_stock_balance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_total    integer;
    v_free     integer;
    v_reserved integer;
BEGIN
    SELECT quantity_total, quantity_available INTO v_total, v_free
      FROM donations WHERE donation_id = NEW.donation_id;
    SELECT coalesce(sum(quantity), 0) INTO v_reserved
      FROM reservations WHERE donation_id = NEW.donation_id AND status <> 'cancelled';
    IF v_free + v_reserved <> v_total THEN
        RAISE EXCEPTION 'Stock mismatch on donation %: % free + % reserved <> % total',
            NEW.donation_id, v_free, v_reserved, v_total USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER donations_stock_balance AFTER INSERT OR UPDATE ON donations
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assert_stock_balance();
CREATE CONSTRAINT TRIGGER reservations_stock_balance AFTER INSERT OR UPDATE ON reservations
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assert_stock_balance();
