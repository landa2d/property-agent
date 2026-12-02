-- D40: the live view's calendar marks the slots offered to the case, so the web role reads
-- the offers (case and slot ids only, nothing personal).
GRANT SELECT ON slot_offers TO web_reader;
