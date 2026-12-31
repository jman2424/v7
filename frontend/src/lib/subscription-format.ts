export type SubscriptionLanguage = 'en' | 'es' | 'fr' | 'ar';
export const subscriptionLocales: Record<SubscriptionLanguage, string> = {
  en: 'en-GB', es: 'es-ES', fr: 'fr-FR', ar: 'ar-u-nu-arab'
};

export function subscriptionMoney(pence: number, locale: string): string {
  return new Intl.NumberFormat(locale, {style: 'currency', currency: 'GBP'}).format(pence / 100);
}

export function subscriptionPrice(pence: number, discountPercent = 0, vatPercent = 20) {
  // Prices and discounts are stored in pence; show the same rounded line amount
  // and exclusive VAT as checkout rather than round a floating-point total.
  const beforeVat = Math.round(pence * (100 - discountPercent) / 100);
  const vat = Math.round(beforeVat * vatPercent / 100);
  return {beforeVat, vat, total: beforeVat + vat};
}

export function subscriptionMonth(value: string, locale: string): string {
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(value)) return value;
  return new Intl.DateTimeFormat(locale, {month: 'long', year: 'numeric', timeZone: 'UTC'})
    .format(new Date(value + '-01T00:00:00Z'));
}

export function subscriptionCreditAlerts<T extends {code: string}>(alerts: T[]): T[] {
  const requiresReview = alerts.some(alert => ['financial_review_required', 'pricing_unavailable'].includes(alert.code));
  return alerts.filter(alert => alert.code !== 'low_credit' || !requiresReview);
}

const billingErrors: Record<string, string> = {
  invalid_discount_code: 'This discount code is not valid.',
  discount_does_not_stack: 'This offer cannot be combined with your saved discount.',
  first_month_discount_new_subscription_only: 'This first-month offer is only available before your first subscription.',
  checkout_promotion_changed_refresh: 'Your offer changed. Refresh payments before continuing.',
  discount_not_applicable: 'This offer does not apply to this charge.',
  stripe_discount_invalid: 'The discount could not be applied. Contact your platform administrator.',
  existing_subscription_requires_review: 'Contact your platform administrator to change an existing subscription.',
  paid_setup_plan_requires_review: 'Contact your platform administrator before changing a plan with paid assistance.',
  existing_setup_requires_review: 'Contact your platform administrator to review your existing plan.',
  cancel_pending_checkout_before_changing_plan: 'Cancel the pending checkout before choosing another plan.',
  checkout_creation_in_progress: 'A checkout is being prepared. Refresh payments shortly.',
  payment_processing_refresh_soon: 'Your payment is processing. Refresh payments shortly.',
  stripe_setup_required: 'Payments are not connected. Contact your platform administrator.',
  stripe_tax_rate_must_be_20_percent_exclusive: 'Payment tax settings need review by your platform administrator.',
  whatsapp_included_in_subscription: 'WhatsApp is already included in this plan.',
  extra_usage_charges_disabled: 'Extra usage charges are disabled for this plan.',
  setup_assistance_paused: 'New setup assistance is temporarily paused. You can still subscribe and set up V7 yourself. Already-paid assistance remains supported.',
  implementation_already_paid: 'Assistance is already paid.',
  active_platform_subscription_required: 'Activate your platform subscription first.',
  api_charge_not_approved: 'This API charge has not been approved.',
  subscription_already_exists: 'A subscription already exists. Refresh payments.',
  checkout_plan_changed_refresh: 'Your selected plan changed. Refresh payments before continuing.',
  whatsapp_subscription_required: 'An active WhatsApp subscription is required.',
  subscription_required: 'A subscription is required to manage payments.',
  subscription_already_cancelling: 'Renewal is already cancelled. Refresh payments to see the end date.',
  scheduled_subscription_requires_review: 'This subscription has a scheduled change. Contact your platform administrator.',
  subscription_change_requires_review: 'This subscription needs review before its plan can change. Contact your platform administrator.',
  subscription_plan_already_active: 'This is already your current plan.',
  scheduled_change_pending: 'A plan change is scheduled. Keep your current plan first if you want to make a different change.',
  no_scheduled_change: 'There is no scheduled plan change. Refresh payments.',
  subscription_not_cancelling: 'Your subscription is not set to end. Refresh payments.',
  invalid_billing_interval: 'Choose monthly or yearly billing.',
  yearly_billing_unavailable: 'Yearly billing is not available yet. Choose monthly billing or try again later.',
  first_month_offer_monthly_only: 'Your first-month offer applies to monthly billing. Choose monthly billing to use it.',
  referral_reward_monthly_billing_only: 'Referral rewards apply to monthly billing only. Your reward stays available.',
  choose_a_completed_month: 'Choose a completed usage month.',
  invalid_api_charge: 'Enter a valid API charge amount.',
  month_already_approved: 'This usage month has already been approved.',
  internal_business_has_no_customer_subscription: 'This internal workspace does not require a customer subscription.',
  unknown_billing_plan: 'Choose an available plan.',
  promotion_unavailable: 'This offer is paused for new claims. Choose another active offer or continue at the standard price.',
  company_owner_required: 'Only your business owner can manage payments.',
  business_approval_required: 'Business approval is required before this purchase. Open My application.',
  budget_active_business_required: 'Activate your business subscription before setting up monthly AI credit.',
  budget_monthly_checkout_pending: 'A monthly AI credit checkout is already pending. Complete or cancel it before starting another.',
  budget_checkout_unavailable: 'AI credit checkout is currently unavailable. Refresh payments or contact your platform administrator.',
  trial_billing_unavailable: 'The 14-day trial cannot start yet because trial billing is not ready on this service. No payment has been taken. Contact your platform administrator.',
  trial_credit_ceiling: 'The trial includes £1 of free AI credit. Extra credit cannot be added during the trial.',
  forbidden: 'You do not have permission for this billing action.',
  unauthorized: 'Your sign-in has expired. Sign in again.',
};

export function subscriptionError(code: string): string {
  return billingErrors[code] || (Object.values(billingErrors).includes(code) ? code :
    'Billing could not be updated. Refresh payments and try again, or contact your platform administrator.');
}
