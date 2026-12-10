-- v259 — keep the `coders` block a paired machine's bastion puts on its beat.
--
-- A bastion in coder mode (client-go coders.go coderHeartbeat) sends, beside
-- the `coders` capability, how many coding runs it allows (max), how many it
-- has (running, running_mine), this Host's grant limit (grant_max) and its
-- memory: per run, available and the budget runs may use. The Host places a
-- coding job across every paired machine by that room
-- (server/applications/coding_placement.free_runs_of), and the heartbeat
-- writer had no column for it.
--
-- REPLACED on every beat, not kept when absent: the box omits the block
-- whenever it would refuse a run-up from this pairing.
--
-- NULL on rows from older bastions and on machines not offering coding runs.
-- Additive and idempotent; forward-only.

BEGIN;

ALTER TABLE network_bastion_heartbeat ADD COLUMN IF NOT EXISTS coders JSONB;

COMMIT;
