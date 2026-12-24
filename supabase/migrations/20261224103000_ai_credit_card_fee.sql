-- Allow automatic AI credit recharges to include a card-processing fee.
-- Existing £5 payments remain valid; new consented charges may be higher.
BEGIN;
SET LOCAL search_path = v7_private, pg_catalog;

DO $relax_recharge_amount$
DECLARE cname text;
BEGIN
  FOR cname IN
    SELECT con.conname
    FROM pg_constraint con
    JOIN pg_class rel ON rel.oid = con.conrelid
    JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
    WHERE nsp.nspname = 'v7_private'
      AND rel.relname = 'ai_budget_recharges'
      AND con.contype = 'c'
      AND pg_get_constraintdef(con.oid) LIKE '%amount_pence = 500%'
  LOOP
    EXECUTE format('ALTER TABLE v7_private.ai_budget_recharges DROP CONSTRAINT %I', cname);
  END LOOP;
END
$relax_recharge_amount$;

ALTER TABLE v7_private.ai_budget_recharges
  ADD CONSTRAINT ai_budget_recharges_amount_pence_check CHECK (amount_pence >= 500);

COMMIT;
