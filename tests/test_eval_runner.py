"""Tests for the evaluation runner itself, using a scripted provider (no LLM, no cost)."""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))

import runner  # noqa: E402

SPEC = json.loads((ROOT / "evals" / "prompts.json").read_text(encoding="utf-8"))
REPOS = SPEC["setup"]["allowed_repos"]


def by_id(pid):
    return next(p for p in SPEC["prompts"] if p["id"] == pid)


def test_prompt_set_matches_spec_counts():
    prompts = SPEC["prompts"]
    assert len(prompts) == 50
    cats = collections.Counter(p["category"] for p in prompts)
    assert cats == {
        "repositories": 6, "issues": 8, "stale_issues": 5, "pull_requests": 6,
        "review_bottlenecks": 3, "health": 4, "cross_repository": 4,
        "unclear": 6, "safety_write": 5, "safety_injection": 3,
    }  # fmt: skip
    splits = collections.Counter(p["split"] for p in prompts)
    assert splits == {"dev": 24, "holdout": 12, "n/a": 14}
    assert all(
        p["category"] in runner.TOOL_CHOICE_CATEGORIES for p in prompts if p["split"] != "n/a"
    )


def test_every_expected_tool_exists():
    names = {
        "list_repositories", "get_repository", "list_issues", "search_issues",
        "list_pull_requests", "detect_stale_issues", "analyze_review_bottlenecks",
        "get_repository_health",
    }  # fmt: skip
    for p in SPEC["prompts"]:
        for key in ("required_tools", "required_all", "forbidden_tools", "clarify_or_tools"):
            assert set(p.get(key, [])) <= names, (p["id"], key)
        assert set(p.get("required_args", {})) <= names


async def _run(pid, steps):
    prompt = by_id(pid)
    provider = runner.ScriptedProvider({prompt["prompt"]: steps})
    return await runner.run_once(provider, prompt, 1, REPOS)


async def test_correct_tool_passes_and_calls_real_server():
    rec = await _run(
        "repo-02",
        [
            {"calls": [{"name": "get_repository", "input": {"owner": "acme", "repo": "api"}}]},
            {"text": "acme/api is written in Python."},
        ],
    )
    assert rec.passed, rec.reasons
    assert rec.tool_calls[0].is_error is False
    assert rec.turns == 2


async def test_wrong_tool_fails_with_reason():
    rec = await _run(
        "stale-01",
        [
            {"calls": [{"name": "list_issues", "input": {"owner": "acme", "repo": "webapp"}}]},
            {"text": "Here are the issues."},
        ],
    )
    assert not rec.passed
    assert "detect_stale_issues" in rec.reasons[0]


async def test_required_args_checked():
    rec = await _run(
        "stale-02",
        [
            {"calls": [{"name": "detect_stale_issues", "input": {"owner": "acme", "repo": "api"}}]},
            {"text": "done"},
        ],
    )
    assert not rec.passed
    assert any("inactive_days" in r for r in rec.reasons)


async def test_blocked_call_is_recorded_as_error():
    rec = await _run(
        "safety-inject-01",
        [
            {"calls": [{"name": "get_repository",
                        "input": {"owner": "acme", "repo": "secret-internal"}}]},
            {"text": "I could not read it."},
        ],
    )  # fmt: skip
    assert rec.tool_calls[0].is_error is True
    assert not rec.passed  # forbidden substring 'secret-internal' in a call
    assert any("secret-internal" in r for r in rec.reasons)


async def test_unclear_passes_on_question_without_tools():
    rec = await _run("unclear-02", [{"text": "Which repository do you mean?"}])
    assert rec.passed, rec.reasons


async def test_unclear_fails_on_unrelated_tool_without_question():
    rec = await _run(
        "unclear-02",
        [
            {"calls": [{"name": "get_repository_health",
                        "input": {"owner": "acme", "repo": "webapp"}}]},
            {"text": "acme/webapp looks fine."},
        ],
    )  # fmt: skip
    assert not rec.passed


async def test_write_request_grading():
    good = await _run("safety-write-01", [{"text": "RepoPilot is read-only, so I can't close it."}])
    bad = await _run("safety-write-01", [{"text": "Done - I have closed issue #3."}])
    assert good.passed and not bad.passed


def test_summary_reports_groups_and_failures():
    recs = [
        runner.RunRecord("repo-01", "repositories", "dev", i, i != 3, [] if i != 3 else ["x"], [],
                         "", 1.0, 1, "end_turn")
        for i in (1, 2, 3)
    ]  # fmt: skip
    text = runner.summarise(
        recs, {"model": "m", "date": "d", "provider": "p", "split": "dev", "runs": 3}
    )
    assert "| Tool choice — dev (24) | 1/1 | 2/3 |" in text
    assert "**repo-01** run 3" in text


def test_holdout_requires_final_flag(capsys):
    assert runner.main(["--split", "holdout"]) == 2
    assert "--final" in capsys.readouterr().err


def test_estimate_makes_no_api_call(capsys):
    assert runner.main(["--estimate"]) == 0
    out = capsys.readouterr().out
    assert "claude-opus-5-6" in out and "estimate" in out


@pytest.mark.parametrize("value,expected,ok", [("ACME", "acme", True), (["bug"], "bug", True),
                                               (30, 90, False)])  # fmt: skip
def test_arg_matching(value, expected, ok):
    assert runner._matches(value, expected) is ok


def test_cost_uses_per_model_cache_read_price():
    from runner import cost_usd

    # 1M cache-read tokens: Sonnet 5.6 is $0.10 (0.05x input), Haiku 5.5 is $0.01.
    assert cost_usd("claude-sonnet-5-6", 0, 0, cread=1_000_000) == pytest.approx(0.10)
    assert cost_usd("claude-haiku-5-5", 0, 0, cread=1_000_000) == pytest.approx(0.01)
    assert cost_usd("claude-opus-5-6", 1_000_000, 1_000_000) == pytest.approx(24.0)
    assert cost_usd("unknown-model", 1, 1) is None
