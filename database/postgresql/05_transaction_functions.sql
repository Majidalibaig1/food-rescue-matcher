-- 05 · Transaction-safe reservation lifecycle
-- Every function locks in the same order (donation, request, reservation),
-- so two callers can wait for each other but never deadlock.

CREATE FUNCTION reserve_donation(
    p_donation_id bigint, p_request_id bigint, p_quantity integer,
    p_match_score numeric, p_idempotency_key uuid)
RETURNS reservations
LANGUAGE plpgsql AS $$
DECLARE
    v_donation donations;
    v_request  requests;
    v_check    record;
    v_result   reservations;
BEGIN
    SELECT * INTO v_donation FROM donations WHERE donation_id = p_donation_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Donation % does not exist', p_donation_id USING ERRCODE = 'P0002';
    END IF;
    SELECT * INTO v_request FROM requests WHERE request_id = p_request_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Request % does not exist', p_request_id USING ERRCODE = 'P0002';
    END IF;

    -- Same key again: return the first result instead of reserving twice.
    SELECT * INTO v_result FROM reservations WHERE idempotency_key = p_idempotency_key;
    IF FOUND THEN
        IF (v_result.donation_id, v_result.request_id, v_result.quantity)
           IS DISTINCT FROM (p_donation_id, p_request_id, p_quantity) THEN
            RAISE EXCEPTION 'This idempotency key was used for a different reservation'
                USING ERRCODE = 'P0001';
        END IF;
        RETURN v_result;
    END IF;

    -- Rules are checked again now that both rows are locked.
    SELECT * INTO v_check FROM check_match(p_donation_id, p_request_id);
    IF NOT v_check.eligible THEN
        RAISE EXCEPTION 'This donation no longer matches the request' USING ERRCODE = 'P0001';
    END IF;
    IF p_quantity IS NULL OR p_quantity < 1 THEN
        RAISE EXCEPTION 'Quantity must be at least 1' USING ERRCODE = 'P0001';
    END IF;
    IF p_quantity > v_donation.quantity_available THEN
        RAISE EXCEPTION 'Only % left in this donation', v_donation.quantity_available USING ERRCODE = 'P0001';
    END IF;
    IF p_quantity > v_request.quantity_needed - v_request.quantity_fulfilled THEN
        RAISE EXCEPTION 'The request only needs % more',
            v_request.quantity_needed - v_request.quantity_fulfilled USING ERRCODE = 'P0001';
    END IF;

    UPDATE donations
       SET quantity_available = quantity_available - p_quantity,
           status = CASE WHEN quantity_available = p_quantity THEN 'reserved' ELSE status END
     WHERE donation_id = p_donation_id;
    UPDATE requests
       SET quantity_fulfilled = quantity_fulfilled + p_quantity,
           status = CASE WHEN quantity_fulfilled + p_quantity = quantity_needed
                         THEN 'fulfilled' ELSE status END
     WHERE request_id = p_request_id;
    INSERT INTO reservations (donation_id, request_id, quantity, match_score, distance_km,
                              pickup_code, idempotency_key)
    VALUES (p_donation_id, p_request_id, p_quantity, p_match_score, v_check.distance_km,
            upper(substr(md5(gen_random_uuid()::text), 1, 6)), p_idempotency_key)
    RETURNING * INTO v_result;
    RETURN v_result;
END $$;

CREATE FUNCTION cancel_reservation(p_reservation_id bigint)
RETURNS reservations
LANGUAGE plpgsql AS $$
DECLARE
    v_res reservations;
BEGIN
    SELECT * INTO v_res FROM reservations WHERE reservation_id = p_reservation_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Reservation % does not exist', p_reservation_id USING ERRCODE = 'P0002';
    END IF;
    PERFORM 1 FROM donations WHERE donation_id = v_res.donation_id FOR UPDATE;
    PERFORM 1 FROM requests  WHERE request_id  = v_res.request_id  FOR UPDATE;

    UPDATE reservations SET status = 'cancelled', closed_at = now()
     WHERE reservation_id = p_reservation_id AND status = 'reserved'
    RETURNING * INTO v_res;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Only an active reservation can be cancelled' USING ERRCODE = 'P0001';
    END IF;

    UPDATE donations
       SET quantity_available = quantity_available + v_res.quantity,
           status = (CASE WHEN upper(pickup_window) <= now() THEN 'expired'
                          ELSE 'available' END)::donation_status
     WHERE donation_id = v_res.donation_id;
    UPDATE requests
       SET quantity_fulfilled = quantity_fulfilled - v_res.quantity,
           status = (CASE WHEN upper(pickup_window) <= now() THEN 'expired'
                          ELSE 'open' END)::request_status
     WHERE request_id = v_res.request_id;
    RETURN v_res;
END $$;

CREATE FUNCTION collect_reservation(p_reservation_id bigint, p_pickup_code text)
RETURNS reservations
LANGUAGE plpgsql AS $$
DECLARE
    v_res reservations;
BEGIN
    SELECT * INTO v_res FROM reservations WHERE reservation_id = p_reservation_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Reservation % does not exist', p_reservation_id USING ERRCODE = 'P0002';
    END IF;
    IF v_res.pickup_code IS DISTINCT FROM upper(btrim(p_pickup_code)) THEN
        RAISE EXCEPTION 'Wrong pickup code' USING ERRCODE = 'P0001';
    END IF;
    PERFORM 1 FROM donations WHERE donation_id = v_res.donation_id FOR UPDATE;

    UPDATE reservations SET status = 'collected', closed_at = now()
     WHERE reservation_id = p_reservation_id AND status = 'reserved'
    RETURNING * INTO v_res;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Only an active reservation can be collected' USING ERRCODE = 'P0001';
    END IF;

    -- The donation is finished once nothing is left and nobody is still due.
    UPDATE donations d SET status = 'collected'
     WHERE d.donation_id = v_res.donation_id AND d.quantity_available = 0
       AND NOT EXISTS (SELECT 1 FROM reservations r
                       WHERE r.donation_id = d.donation_id AND r.status = 'reserved');
    RETURN v_res;
END $$;

CREATE FUNCTION expire_stale() RETURNS void
LANGUAGE sql AS $$
    UPDATE donations SET status = 'expired'
     WHERE status = 'available' AND upper(pickup_window) <= now();
    UPDATE requests SET status = 'expired'
     WHERE status = 'open' AND upper(pickup_window) <= now();
$$;
