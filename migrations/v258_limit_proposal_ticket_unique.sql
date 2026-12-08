-- v258: one OPEN limit-change card per limit, enforced.
--
-- The Host asks the person to change one of their limits with a card
-- (brain/mastercode/runtime/user_limits.py propose). propose reads "is a card
-- for this limit open?" and then inserts. Two run threads can propose the
-- same limit at the same moment, both read "none", and both insert. The read
-- cannot close that; this index does. The loser's insert fails with a unique
-- violation and propose answers with the winner's card. Same shape as v177
-- (phase-gate cards) and v178 (support cards).
--
-- Keyed on the same expressions propose's read uses:
-- metadata->>'kind' = 'limit_change_proposal' (user_limits.PROPOSAL_KIND) and
-- metadata->'limit_change'->>'name' (user_limits.PAYLOAD_KEY).
--
-- A Host that already lost the race before this index holds two open cards
-- for one limit, and the index cannot be built over them. The newest stays
-- open (propose's read already answered with the newest); the older ones are
-- dismissed with a note saying why, so the person is asked once.
--
-- Partial on purpose: decided cards for the same limit are history and may
-- accumulate (the person kept a limit, the Host asked again later).

BEGIN;

UPDATE entity_tickets t
   SET status = 'dismissed',
       decision = jsonb_build_object(
           'note', 'A second card for the same limit; the newer one is still open.',
           'dismissed', TRUE),
       decided_at = NOW()
 WHERE t.status = 'open'
   AND t.metadata->>'kind' = 'limit_change_proposal'
   AND EXISTS (
       SELECT 1 FROM entity_tickets n
        WHERE n.entity_id = t.entity_id
          AND n.status = 'open'
          AND n.metadata->>'kind' = 'limit_change_proposal'
          AND n.metadata->'limit_change'->>'name' = t.metadata->'limit_change'->>'name'
          AND n.id > t.id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_entity_tickets_open_limit_proposal
    ON entity_tickets (entity_id, (metadata->'limit_change'->>'name'))
    WHERE status = 'open' AND metadata->>'kind' = 'limit_change_proposal';

COMMIT;
