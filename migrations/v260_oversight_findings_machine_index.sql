-- v260: an index for the oversight reads that name one machine's open rows.
--
-- Each store pass moves last_seen on a machine's open listener rows
-- (brain/mastercode/runtime/oversight.py _REFRESH_LISTENER_SQL: machine = $1
-- AND resolved_at IS NULL), once per online machine; an agent's read of one
-- machine (server/agent_access/reads.py) filters the same way. Until now the
-- table had only (resolved_at, severity) and the unique key, so each of those
-- statements scanned the whole table.
--
-- Partial on open rows because every one of those reads is: resolved rows are
-- history and only grow.

CREATE INDEX IF NOT EXISTS oversight_findings_machine_open_idx
    ON oversight_findings (machine)
    WHERE resolved_at IS NULL;
