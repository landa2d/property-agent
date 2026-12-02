-- D42 review: a request to the owner is one plain line of the tenant's words, so it cannot
-- carry lines that read like decisions where it is shown (the turn's system message, the
-- notice). The tool says the same, with a test.
ALTER TABLE owner_requests ADD CONSTRAINT owner_requests_one_line
    CHECK (request !~ '[[:cntrl:]]' AND length(request) <= 200);
