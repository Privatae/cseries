-- v257 — a new page is made once per request id.
--
-- The Workbench Start box makes a page with POST /api/projects. A create
-- that timed out in the browser but succeeded on the server was made again
-- when the person retried: a second page and a second Code Repository. The
-- browser now sends the request id it already keeps for that start, and the
-- route answers a repeat with the page the first request made
-- (server/routes/projects.py create_project_once). The id is kept on the page
-- so a repeat that arrives after a restart finds it too, and the unique index
-- makes two creates racing with one id keep one page.
--
-- NULL on every page made without an id (older clients, the Host's own
-- create_project). Additive and idempotent; forward-only.

BEGIN;

ALTER TABLE projects ADD COLUMN IF NOT EXISTS create_request_id TEXT;
-- What the id was sent with (a hash of the start's words and choices), so a
-- repeat with other words is refused after a restart too, not answered with
-- this page. NULL where no id was sent.
ALTER TABLE projects ADD COLUMN IF NOT EXISTS create_request_digest TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_projects_create_request_id
    ON projects (entity_id, create_request_id)
    WHERE create_request_id IS NOT NULL;

COMMIT;
