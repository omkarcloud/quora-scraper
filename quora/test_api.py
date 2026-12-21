"""Offline tests for /quora/users/search (quora/api.py users_search): which
name slots a page reads, the rows it answers, and that a failed slot fails
the call instead of shrinking the list.

    python -m pytest quora/test_api.py -q

The profile page is the real one captured 2026-11-03
(fixtures/page_profile.html, Adam D'Angelo); fetch.fetch_profile_slot is
faked, its own redirect handling is covered in test_fetch.py.
"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quora import api, refs  # noqa: E402
from quora.fetch import QuoraBlocked, QuoraUpstreamError  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
with open(os.path.join(FX, "page_profile.html"), encoding="utf-8") as _f:
    PROFILE_HTML = _f.read()
NOT_A_PROFILE = '<html><title>Quora</title><script>window.ansFrontendGlobals = {}</script></html>'


@pytest.fixture(autouse=True)
def cache(monkeypatch):
    """cached_call over a dict, as the service's cache behaves (exceptions
    are never stored)."""
    rows = {}

    def cached_call(namespace, data, fn, ttl, cache=True, refresh=False):
        key = (namespace, json.dumps(data, sort_keys=True))
        if key not in rows or refresh:
            rows[key] = copy.deepcopy(fn(**data))
        return copy.deepcopy(rows[key])
    monkeypatch.setattr(api, "cached_call", cached_call)
    return rows


@pytest.fixture
def slots(monkeypatch):
    """Fake fetch_profile_slot: `answers[slug]` is the outcome (a tuple, None
    or an exception); asked slugs are recorded."""
    state = {"answers": {}, "asked": []}

    def fake(slug, same_name):
        state["asked"].append(slug)
        answer = state["answers"].get(slug)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(api, "fetch_profile_slot", fake)
    return state


def test_page_one_reads_ten_slots_and_keeps_profiles_in_slot_order(slots):
    slots["answers"] = {
        "Adam-DAngelo": ("profile", "Adam-DAngelo", PROFILE_HTML),
        "Adam-DAngelo-1": ("renamed", "RP-913", None),   # owner changed name: left out
        # an old spelling of slot 2 redirected to the same profile: listed once
        "Adam-DAngelo-2": ("profile", "Adam-DAngelo", PROFILE_HTML),
    }
    result = api.users_search(query="Adam D'Angelo", page=1)
    assert sorted(slots["asked"]) == sorted(["Adam-DAngelo"] + [f"Adam-DAngelo-{i}" for i in range(1, 10)])
    assert result["query"] == "Adam D'Angelo" and result["profile_name"] == "Adam-DAngelo"
    assert result["pagination"] == {"page": 1, "items_per_page": 10, "has_next": True,
                                    "total_pages": None, "total_count": None}
    assert len(result["results"]) == 1
    row = result["results"][0]
    assert row["username"] == "Adam-DAngelo" and row["id"] == 335 and row["name"] == "Adam D'Angelo"
    assert row["link"] == "https://www.quora.com/profile/Adam-DAngelo"
    assert row["stats"]["followers"] > 0 and row["stats"]["answers"] > 0
    assert row["image"] and row["credential"]
    assert set(row) >= {"bio", "credentials", "knows_about", "joined_at", "is_verified"}


def test_later_page_reads_its_own_slots(slots):
    api.users_search(query="Priya Raman", page=3)
    assert sorted(slots["asked"]) == sorted(f"Priya-Raman-{i}" for i in range(20, 30))


def test_a_name_with_no_profiles_is_an_empty_last_page(slots):
    result = api.users_search(query="Zzqx Blorf", page=1)
    assert result["results"] == [] and result["pagination"]["has_next"] is False


def test_a_page_of_renamed_slots_still_has_next(slots):
    slots["answers"] = {"Priya-Raman-3": ("renamed", "RP-913", None)}
    result = api.users_search(query="Priya Raman", page=1)
    assert result["results"] == [] and result["pagination"]["has_next"] is True


def test_same_name_accepts_a_name_ending_in_a_number(monkeypatch):
    checks = []

    def fake(slug, same_name):
        checks.append(same_name)
        return None
    monkeypatch.setattr(api, "fetch_profile_slot", fake)
    api.users_search(query="Agent 47", page=1)
    same_name = checks[0]
    assert same_name("AGENT-47") and same_name("agent-47-12")
    assert not same_name("Agent") and not same_name("RP-913")


def test_a_failed_slot_fails_the_call_and_is_not_cached(slots, cache):
    slots["answers"] = {"John-Smith": ("profile", "John-Smith", PROFILE_HTML),
                        "John-Smith-4": QuoraBlocked("HTTP 403 for profile John-Smith-4")}
    with pytest.raises(QuoraBlocked):
        api.users_search(query="John Smith", page=1)
    assert cache == {}


def test_a_profile_url_that_serves_no_profile_is_a_failure(slots):
    slots["answers"] = {"John-Smith": ("profile", "John-Smith", NOT_A_PROFILE)}
    with pytest.raises(QuoraUpstreamError):
        api.users_search(query="John Smith", page=1)


@pytest.mark.parametrize("query, slug", [
    ("john smith", "John-Smith"),
    ("  Priya   Raman ", "Priya-Raman"),
    ("Adam D'Angelo", "Adam-DAngelo"),
    ("Mary-Jane Watson", "Mary-Jane-Watson"),
    ("John A. Smith", "John-A-Smith"),
    ("José García", "José-García"),
    ("राहुल शर्मा", "राहुल-शर्मा"),
    ("dangelo", "Dangelo"),
])
def test_name_slug(query, slug):
    assert refs.name_slug(query) == slug


@pytest.mark.parametrize("value", ["", "   ", "!!!", "-- __"])
def test_name_slug_rejects_names_without_letters(value):
    with pytest.raises(ValueError):
        refs.name_slug(value)


def test_slot_helpers():
    assert refs.slot_slug("John-Smith", 0) == "John-Smith"
    assert refs.slot_slug("John-Smith", 12) == "John-Smith-12"
    assert refs.strip_slot("PRIYA-RAMAN-180") == "PRIYA-RAMAN"
    assert refs.name_key("PRIYA-RAMAN") == refs.name_key("Priya-Raman") == "priyaraman"
    assert refs.name_key("Adam-D-Angelo") == refs.name_key("Adam-DAngelo")
    assert refs.profile_name_of("https://www.quora.com/profile/RP-913") == "RP-913"
    assert refs.profile_name_of("/profile/Jos%C3%A9-Garc%C3%ADa") == "José-García"
    assert refs.profile_name_of("https://www.quora.com/topic/Elon-Musk") is None
    assert refs.profile_name_of("https://www.quora.com/Zzqx-Blorf") is None
    assert refs.profile_name_of(None) is None
