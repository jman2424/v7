BEGIN;
ALTER TABLE v7_private.billing_plan_choices
  DROP CONSTRAINT billing_plan_choices_kind_check,
  DROP CONSTRAINT billing_plan_choices_plan_id_check,
  ADD CONSTRAINT billing_plan_choices_kind_plan_check CHECK (
    (kind IN ('platform', 'implementation') AND plan_id IN ('starter', 'business', 'scale'))
    OR (kind = 'ai_monthly' AND plan_id IN ('gbp_10', 'gbp_25', 'gbp_50'))
  );
COMMIT;
