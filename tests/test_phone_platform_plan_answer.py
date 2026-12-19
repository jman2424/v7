"""Phone treats only the deterministic live plan-catalogue reply as verified; every other reply keeps its review gate."""
import pytest

from service.channel_worker import _is_current_platform_plan_answer as plan_answer

PLAN = {'intent': 'faq', 'facts': {'source': 'current_platform_plans'}, 'reply': 'Plans.', 'agent': {'next_action': 'x'}}


def test_live_plan_catalogue_reply_is_accepted():
    assert plan_answer(PLAN)


@pytest.mark.parametrize('change', [
    {'facts': {'source': 'owner_faq'}}, {'facts': {}}, {'facts': None}, {'intent': 'search_product'},
    {'_phone_needs_human': True}, {'agent': {'requested_action': 'refund'}},
])
def test_everything_else_is_still_held_for_review(change):
    assert not plan_answer({**PLAN, **change})


def test_non_dict_result_is_not_accepted():
    assert not plan_answer(None)
