import copy
from datetime import datetime, timedelta, timezone

import pytest

from app import matching
from app.matching import DEFAULT_PROFILE, evaluate, matched_title, salaries_from_text

NOW = datetime(2026, 12, 24, 18, tzinfo=timezone.utc)


def job(**overrides):
    base = {"title": "Senior Product Manager", "company": "Acme", "locations": ["Vancouver, BC"], "workplace": "hybrid",
            "description": "", "salaries": [], "tags": [], "posted_at": NOW - timedelta(days=2),
            "canada_presence": False, "applicants": None}
    return base | overrides


def score(**overrides):
    result = evaluate(job(**overrides), DEFAULT_PROFILE, now=NOW)
    return result and result["score"]


@pytest.mark.parametrize("title,expected", [
    ("Senior Product Manager, Growth", "Senior Product Manager"),
    ("Sr. Product Manager", "Senior Product Manager"),
    ("Senior Technical Product Manager", "Senior Product Manager"),
    ("AI-Native Product Manager", "AI Product Manager"),
    ("Product Manager, Machine Learning", "AI Product Manager"),
    ("Founding Product Manager", "Founding Product Manager"),
    ("Product Manager, E-Commerce", "Ecommerce Product Manager"),
    ("Product Builder", "Product Builder"),
    ("AI Product Builder", "AI Product Builder"),
])
def test_wanted_titles(title, expected):
    index = matched_title(title, DEFAULT_PROFILE["titles"], DEFAULT_PROFILE["exclude_words"])
    assert DEFAULT_PROFILE["titles"][index] == expected


@pytest.mark.parametrize("title", [
    "Associate Product Manager, AI", "Senior Product Marketing Manager", "Product Manager",
    "Junior AI Product Manager", "Senior Manager, Product Marketing", "Senior Product Designer",
    "AI Product Manager Co-op",
])
def test_unwanted_titles(title):
    assert matched_title(title, DEFAULT_PROFILE["titles"], DEFAULT_PROFILE["exclude_words"]) is None


@pytest.mark.parametrize("fields,ok", [
    ({"locations": ["Burnaby, British Columbia"], "workplace": "onsite"}, True),
    ({"locations": ["Vancouver, WA"], "workplace": "onsite"}, False),
    ({"locations": ["Vancouver, Washington, United States"], "workplace": "hybrid"}, False),
    ({"locations": ["Toronto, Ontario"], "workplace": "hybrid"}, False),
    ({"locations": ["Toronto, Ontario"], "workplace": "remote"}, True),
    ({"locations": ["Canada"], "workplace": ""}, True),
    ({"locations": ["Remote - US"], "workplace": ""}, False),
    ({"locations": ["Remote - US"], "workplace": "", "canada_presence": True}, True),
    ({"locations": ["Remote - United States"], "workplace": "", "canada_presence": True}, True),
    ({"locations": ["United States"], "workplace": "", "canada_presence": True}, True),
    ({"locations": ["Boston, Massachusetts, United States"], "workplace": "", "canada_presence": True}, False),
    ({"locations": ["Remote"], "workplace": "", "canada_presence": True}, True),
    ({"locations": ["Remote - Germany"], "workplace": "", "canada_presence": True}, False),
    ({"locations": ["London, UK"], "workplace": "remote", "canada_presence": True}, False),
    ({"locations": ["New York, NY", "Vancouver, BC"], "workplace": "onsite"}, True),
])
def test_locations(fields, ok):
    assert (evaluate(job(**fields), DEFAULT_PROFILE, now=NOW) is not None) == ok


@pytest.mark.parametrize("low,high,currency,ok", [
    (101800, 124400, "CAD", False), (120000, 135000, "CAD", True), (400000, 500000, "CAD", True),
    (401000, 500000, "CAD", False), (70000, 89000, "USD", False), (85000, 95000, "USD", True),
])
def test_salary_uses_each_currency_range(low, high, currency, ok):
    pay = [{"min": low, "max": high, "currency": currency}]
    assert (score(salaries=pay) is not None) == ok


def test_unlisted_salary_is_kept_but_can_be_turned_off():
    assert score() is not None
    strict = copy.deepcopy(DEFAULT_PROFILE) | {"include_unlisted_salary": False}
    assert evaluate(job(), strict, now=NOW) is None


@pytest.mark.parametrize("text,canadian,expected", [
    ("The range is $130,000 - $180,000 CAD per year", False, (130000, 180000, "CAD")),
    ("CA$160K – CA$300K", False, (160000, 300000, "CAD")),
    ("Pay: $150,000.00 to $190,000.00", True, (150000, 190000, "CAD")),
    ("Pay: $150,000.00 to $190,000.00", False, (150000, 190000, "USD")),
    ("USD 120000-150000", True, (120000, 150000, "USD")),
])
def test_salary_from_text(text, canadian, expected):
    found = salaries_from_text(text, canadian)[0]
    assert (found["min"], found["max"], found["currency"]) == expected


def test_non_salary_numbers_are_ignored():
    assert salaries_from_text("We serve 100,000 to 200,000 users and raised $20M to $50M", True) == []


def test_ranking_preferences():
    assert score() > score(title="AI Product Manager") > score(title="Product Builder")
    assert score() > score(locations=["Canada"], workplace="remote")
    assert score(tags=["retail"]) > score(tags=["startup"]) > score(tags=["tech"]) > score()
    assert score(posted_at=NOW - timedelta(hours=3)) > score()


def test_applicants_over_limit_lower_the_rank():
    assert score(applicants=100) == score(applicants=None)
    assert score(applicants=101) < score()


def test_only_role_and_company_dismissals_change_ranking():
    def with_feedback(reason, title="Senior Product Manager, Payments", company="Other"):
        item = {"title": title, "company": company, "reason": reason}
        return evaluate(job(title="Senior Product Manager, Payments"), DEFAULT_PROFILE, [item], NOW)["score"]

    base = score(title="Senior Product Manager, Payments")
    assert with_feedback("role") < base
    assert with_feedback("role", title="Senior Product Manager, Ads") == base
    assert with_feedback("company", company="acme") < base
    assert with_feedback("stale", company="Acme") == base
    assert with_feedback("other", company="Acme") == base


def test_role_feedback_when_the_title_has_only_target_words():
    title = "Senior Product Manager - Agentic Commerce"

    def after_dismissing(company):
        item = {"title": title, "company": company, "reason": "role"}
        return evaluate(job(title=title), DEFAULT_PROFILE, [item], NOW)["score"]

    assert after_dismissing("Acme") < score(title=title) == after_dismissing("Other")


def test_stale_after_seven_days():
    assert matching.is_stale(NOW - timedelta(days=7, minutes=1), DEFAULT_PROFILE, NOW)
    assert not matching.is_stale(NOW - timedelta(days=6, hours=23), DEFAULT_PROFILE, NOW)
