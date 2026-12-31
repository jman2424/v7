"""Non-fatal inventory of later PostgreSQL objects used after schema version 11."""
from __future__ import annotations

from service import session_store

# Each later migration lists the tables, functions or constraints an operator can check.
# Missing objects never stop startup; the operator readiness view reports them.
LATER_MIGRATIONS = (
    {
        'id': '202610140001_referrals.sql',
        'objects': (
            ('table', 'referral_program'), ('table', 'referral_codes'),
            ('table', 'referral_claims'), ('table', 'referral_rewards'),
        ),
    },
    {
        'id': '202610140002_referral_program_lock.sql',
        'objects': (('function', 'set_referral_program(text,boolean)'),),
    },
    {
        'id': '202610140003_referral_joining_setup_free.sql',
        'objects': (
            ('column', 'referral_program.joining_setup_percent'),
            ('column', 'referral_claims.joining_setup_percent'),
        ),
    },
    {
        'id': '20261017192010_conversation_memory_and_plan_changes.sql',
        'objects': (('table', 'conversation_memory'), ('table', 'billing_plan_changes')),
    },
    {
        'id': '20261019042000_email_login_discovery.sql',
        'objects': (('function', 'email_login_tenants(text)'),),
    },
    {
        'id': '20261027152910_telemetry_pending_tenants.sql',
        'objects': (('table', 'telemetry_pending_tenants'),),
    },
    {
        'id': '20261030070724_business_channel_operations.sql',
        'objects': (('table', 'business_operations'),),
    },
    {
        'id': '20261031204333_business_applications.sql',
        'objects': (
            ('table', 'business_applications'), ('table', 'business_application_events'),
            ('table', 'business_application_settings'), ('table', 'business_application_permits'),
            ('table', 'business_application_notifications'),
            ('function', 'business_application_operator()'),
        ),
    },
    {
        'id': '20261101171037_ai_budget.sql',
        'objects': (
            ('table', 'ai_budget_settings'), ('table', 'ai_budget_authorisations'),
            ('table', 'ai_budget_recharges'), ('table', 'ai_budget_notifications'),
            ('table', 'ai_budget_events'), ('table', 'ai_budget_payment_costs'),
        ),
    },
    {
        'id': '20261102035654_ai_budget_worker_discovery.sql',
        'objects': (('table', 'ai_budget_work_tenants'),),
    },
    {
        'id': '20261112090000_business_sync.sql',
        'objects': (
            ('table', 'sync_sources'), ('table', 'sync_jobs'),
            ('table', 'sync_items'), ('table', 'sync_changesets'), ('table', 'sync_work_tenants'),
        ),
    },
    {
        'id': '20261113090000_business_sync_consent.sql',
        'objects': (('table', 'sync_consents'),),
    },
    {
        'id': '20261115090000_channel_routes.sql',
        'objects': (('function', 'channel_route_documents()'),),
    },
    {
        'id': '20261115100000_payment_recovery.sql',
        'objects': (('table', 'billing_payment_recovery'),),
    },
    {
        'id': '20261115110000_billing_intervals.sql',
        'objects': (('table', 'billing_interval_choices'),),
    },
    {
        'id': '20261115120000_service_controls.sql',
        'objects': (('table', 'service_controls'),),
    },
    {
        'id': '20261115130000_business_retention.sql',
        'objects': (('table', 'business_retention'),),
    },
    {
        'id': '20261117090000_customer_message_limits.sql',
        'objects': (('table', 'customer_message_limits'), ('table', 'customer_message_counts')),
    },
    {
        'id': '20261120131514_single_use_referrals.sql',
        'objects': (('function', 'signup_owner_exists(text)'),),
    },
    {
        'id': '20261211090000_monthly_credit_plan_choices.sql',
        'objects': (('constraint', 'billing_plan_choices.billing_plan_choices_kind_plan_check'),),
    },
    {
        'id': '20261214090000_channel_activity.sql',
        'objects': (('table', 'channel_activity'),),
    },
    {
        'id': '20261219090000_channel_delivery.sql',
        'objects': (('table', 'channel_address_rules'), ('table', 'channel_feedback')),
    },
    {
        'id': '20261224160000_staff_takeover.sql',
        'objects': (('table', 'staff_takeovers'), ('table', 'staff_messages')),
    },
    {
        'id': '20261226120000_ai_credit_all_in_price.sql',
        'objects': (('constraint', 'ai_budget_recharges.ai_budget_recharges_amount_pence_check'),),
    },
    {
        'id': '20261228140000_live_ring_alerts.sql',
        'objects': (('table', 'live_ring_alerts'),),
    },
    {
        'id': '20261231120000_included_ai_credit_and_trial.sql',
        'objects': (('table', 'billing_included_credit'), ('table', 'billing_included_grants')),
    },
)

# SQLite creates these tables in process. Functions and constraints are PostgreSQL-only.
_SQLITE_TABLES = {
    'referral_program', 'referral_codes', 'referral_claims', 'referral_rewards',
    'conversation_memory', 'billing_plan_changes', 'business_operations',
    'business_applications', 'business_application_events', 'business_application_settings',
    'business_application_permits', 'business_application_notifications',
    'ai_budget_settings', 'ai_budget_recharges', 'billing_payment_recovery',
    'billing_interval_choices', 'service_controls', 'business_retention',
    'customer_message_limits', 'customer_message_counts', 'channel_activity',
    'staff_takeovers', 'staff_messages', 'live_ring_alerts',
    'billing_included_credit', 'billing_included_grants',
}


def _present_postgres(db, kind, name):
    if kind == 'table':
        row = db.execute("SELECT to_regclass(%s) IS NOT NULL", ('v7_private.' + name,)).fetchone()
        return bool(row and row[0])
    if kind == 'function':
        row = db.execute("SELECT to_regprocedure(%s) IS NOT NULL", ('v7_private.' + name,)).fetchone()
        return bool(row and row[0])
    if kind == 'column':
        table, column = name.split('.', 1)
        row = db.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema='v7_private' "
            "AND table_name=%s AND column_name=%s",
            (table, column),
        ).fetchone()
        return bool(row)
    if kind == 'constraint':
        table, constraint = name.split('.', 1)
        row = db.execute(
            "SELECT pg_get_constraintdef(k.oid) FROM pg_constraint k "
            "JOIN pg_class c ON c.oid=k.conrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='v7_private' AND c.relname=%s AND k.conname=%s",
            (table, constraint),
        ).fetchone()
        if not row:
            return False
        definition = row[0] or ''
        if constraint == 'ai_budget_recharges_amount_pence_check':
            return 'amount_pence >= 500' in definition.replace('(', '').replace(')', '')
        return True
    return False


def _present_sqlite(db, kind, name):
    if kind != 'table' or name not in _SQLITE_TABLES:
        return None
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,),
    ).fetchone()
    return bool(row)


def inspect():
    """Return later-migration objects as present, missing or not applicable."""
    backend = 'postgres' if session_store._using_postgres() else 'sqlite'
    migrations = []
    missing = []
    if backend == 'postgres':
        with session_store.postgres_connection() as db:
            for migration in LATER_MIGRATIONS:
                objects = []
                ready = True
                for kind, name in migration['objects']:
                    present = _present_postgres(db, kind, name)
                    objects.append({'kind': kind, 'name': name, 'present': present})
                    if not present:
                        ready = False
                        missing.append(migration['id'] + ':' + name)
                migrations.append({'id': migration['id'], 'ready': ready, 'objects': objects})
    else:
        with session_store.connection() as db:
            for migration in LATER_MIGRATIONS:
                objects = []
                ready = True
                applicable = False
                for kind, name in migration['objects']:
                    present = _present_sqlite(db, kind, name)
                    if present is None:
                        objects.append({'kind': kind, 'name': name, 'present': None, 'status': 'not_applicable'})
                        continue
                    applicable = True
                    objects.append({'kind': kind, 'name': name, 'present': present,
                                    'status': 'present' if present else 'missing'})
                    if not present:
                        ready = False
                        missing.append(migration['id'] + ':' + name)
                migrations.append({
                    'id': migration['id'],
                    'ready': ready if applicable else True,
                    'objects': objects,
                })
    return {
        'backend': backend,
        'ready': not missing,
        'missing': missing,
        'migrations': migrations,
        'startup_fatal': False,
    }


def log_boot_status(logger):
    """Log missing later objects. Never raise: production must keep booting."""
    try:
        report = inspect()
    except Exception:
        logger.exception('Later schema readiness check failed; the application will continue starting')
        return
    if report['backend'] != 'postgres':
        logger.info('Later PostgreSQL migrations are not required on the SQLite backend')
        return
    if report['missing']:
        logger.error(
            'Later schema objects missing; startup continues. Apply the listed migrations. missing=%s',
            ','.join(report['missing']),
        )
    else:
        logger.info('Later schema objects present backend=%s', report['backend'])
