"""
Policy answers: what is allowed out, and what is thrown away.

Azure is replaced at the HTTP layer. The model's draft is scripted, because the
point is that a *wrong* draft never reaches a customer, whoever wrote it.
"""

from __future__ import annotations

import json

import httpx
import pytest
from app import policy
from app.config import settings
from app.server import mcp
from mcp import Client

CABIN = {
    "id": "BAG-1", "title": "Cabin baggage allowance", "policy": "Baggage policy",
    "content": "Every passenger can bring one cabin bag of up to 7 kilograms. It must fit "
               "under the seat. Business passengers can bring two cabin bags.",
}
QUOTE = "Every passenger can bring one cabin bag of up to 7 kilograms."


def draft(answer="You can bring a cabin bag of up to 7 kilograms.", section="BAG-1",
          quote=QUOTE, covered=True):
    return {"covered": covered, "answer": answer,
            "citations": [{"section": section, "quote": quote}] if section else []}


@pytest.fixture
async def azure(monkeypatch):
    """Azure answering with one section and the given draft; records each request."""
    for name in ("azure_openai_endpoint", "azure_search_endpoint"):
        monkeypatch.setattr(settings, name, "https://azure.test")
    monkeypatch.setattr(settings, "azure_openai_api_key", "openai-key")
    monkeypatch.setattr(settings, "azure_search_query_key", "query-key")
    state = {"draft": draft(), "status": {}, "requests": []}

    def handler(request: httpx.Request) -> httpx.Response:
        kind = request.url.path.rsplit("/", 1)[-1]  # embeddings | search | completions
        state["requests"].append((kind, request.headers["api-key"], json.loads(request.content)))
        if kind in state["status"]:
            return httpx.Response(state["status"][kind], text="echo of openai-key")
        return httpx.Response(200, json={
            "embeddings": {"data": [{"embedding": [0.1, 0.2]}]},
            "search": {"value": [CABIN]},
            "completions": {"choices": [{"message": {"content": json.dumps(state["draft"])}}]},
        }[kind])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(policy, "_client", client)
        yield state


async def test_a_checked_answer_names_its_source_and_carries_the_citation(azure) -> None:
    result = await policy.search_policy("how heavy can my cabin bag be?")

    assert result.data["answer"] == ("Here's what our baggage policy says. "
                                     "You can bring a cabin bag of up to 7 kilograms.")
    assert result.data["citations"] == [{"section": "BAG-1", "title": "Cabin baggage allowance",
                                         "policy": "Baggage policy", "quote": QUOTE}]
    # The search gets the read-only key, never the OpenAI one.
    assert [(k, key) for k, key, _ in azure["requests"]] == [
        ("embeddings", "openai-key"), ("search", "query-key"), ("completions", "openai-key")]


@pytest.mark.parametrize(
    ("bad", "because"),
    [
        (draft(section="BAG-9"), "not retrieved"),
        (draft(section=None), "no citation"),
        (draft(quote="Every passenger can bring one cabin bag of up to 70 kilograms."), "quote is not in"),
        (draft(quote="Every passenger can bring one bag. It is free."), "quote is not in"),
        (draft(quote="7 kilograms"), "quote is not in"),          # too short to prove anything
        (draft(answer="You can bring up to 15 kilograms."), "15"),
        (draft(answer="You can bring twelve bags."), "12"),
        (draft(answer="  "), "empty"),
    ],
)
async def test_an_answer_its_source_does_not_support_is_never_said(azure, bad, because) -> None:
    azure["draft"] = bad

    result = await policy.search_policy("how heavy can my cabin bag be?")

    assert result.ok and result.data["covered"] is False
    assert result.data["answer"] == policy.NOT_COVERED
    assert result.data["citations"] == []
    assert because in result.data["rejected_because"]


async def test_a_question_nothing_covers_offers_a_person(azure) -> None:
    azure["draft"] = draft(answer="", section=None, covered=False)

    result = await policy.search_policy("is there wifi?")

    assert (result.data["outcome"], result.data["answer"]) == ("not_covered", policy.NOT_COVERED)
    assert "?" in policy.NOT_COVERED and "person" in policy.NOT_COVERED


async def test_numbers_from_the_question_and_number_words_are_not_inventions(azure) -> None:
    azure["draft"] = draft(answer="No, 9 kilos is too heavy: the limit is seven kilograms.")
    assert (await policy.search_policy("is 9 kilos ok?")).data["covered"] is True


async def test_a_section_cited_by_its_whole_heading_still_counts(azure) -> None:
    """Seen live: "can I bring my cat" was refused over this, about half the time."""
    azure["draft"] = draft(section="[BAG-1] Baggage policy: Cabin baggage allowance")
    result = await policy.search_policy("cabin bag?")
    assert result.data["citations"][0]["section"] == "BAG-1"


async def test_a_quote_may_skip_a_sentence_but_shows_the_gap(azure) -> None:
    azure["draft"] = draft(quote=f"{QUOTE} Business passengers can bring two cabin bags.")
    quoted = (await policy.search_policy("cabin bags?")).data["citations"][0]["quote"]
    assert quoted == f"{QUOTE} … Business passengers can bring two cabin bags."


@pytest.mark.parametrize("service", ["embeddings", "search", "completions"])
@pytest.mark.parametrize(("status", "retryable"), [(503, True), (429, True), (401, False)])
async def test_an_azure_failure_is_a_value_and_leaks_nothing(azure, service, status, retryable) -> None:
    azure["status"] = {service: status}

    result = await policy.search_policy("cabin bag?")

    assert (result.ok, result.error_code, result.retryable) == (False, "POLICY_UNAVAILABLE", retryable)
    assert "openai-key" not in result.error_message


async def test_without_azure_the_tool_says_so(monkeypatch) -> None:
    monkeypatch.setattr(settings, "azure_openai_api_key", "")
    async with Client(mcp) as client:
        result = await client.call_tool("search_policy", {"question": "cabin bag?"})
    assert result.is_error and result.structured_content["error_code"] == "POLICY_NOT_CONFIGURED"
