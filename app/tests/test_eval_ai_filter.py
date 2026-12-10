"""Tests for eval_ai_filter.py — no real Gemini calls.
Run with: python -m pytest app/tests/test_eval_ai_filter.py
"""
import csv
import json
import random

import pytest

from app import dedup
from app import eval_ai_filter
from app.tests.test_ai_filter import JOB, PREFS, _answers, _choice, _noul


def _job(url: str, reason: str | None, margin: float) -> dict:
    return {"url": url, "company": "Acme", "title": "Frontend Engineer", "location": "Remote",
            "reason": reason, "margin": margin}


def test_margin_of_a_rejection_is_its_own_rule():
    answers = _answers(hireable=_noul(0.25), stack_fit={"score": 3.9, "confidence": 0.9})
    assert eval_ai_filter.decision_margin(answers, "not hireable from Canada") == pytest.approx(0.05)


def test_margin_of_a_pass_is_its_closest_threshold():
    answers = _answers(hireable=_noul(0.9), stack_fit={"score": 1.6, "confidence": 0.9})
    assert eval_ai_filter.decision_margin(answers, None) == pytest.approx(0.1 / 4)


def test_sample_is_half_passes_with_rejections_spread_over_rules():
    jobs = ([_job(f"pass-{i}", None, i / 100) for i in range(80)]
            + [_job(f"remote-{i}", "not remote (hybrid)", i / 100) for i in range(60)]
            + [_job(f"hire-{i}", "not hireable from Canada", i / 100) for i in range(60)]
            + [_job("lang-0", "requires a language other than English", 0.2)])

    sample = eval_ai_filter.pick_sample(jobs, size=20, rng=random.Random(1))

    urls = [job["url"] for job in sample]
    assert len(urls) == len(set(urls)) == 20
    assert sum(url.startswith("pass-") for url in urls) == 10
    assert "lang-0" in urls
    assert sum(url.startswith("remote-") for url in urls) in (4, 5)
    assert sum(url.startswith("hire-") for url in urls) in (4, 5)
    # Half of each part are the jobs closest to flipping.
    assert {"pass-0", "pass-1", "pass-2", "pass-3", "pass-4"} <= set(urls)


def test_label_sheet_hides_the_verdict_and_never_overwrites(tmp_path):
    path = tmp_path / "labels.csv"
    eval_ai_filter.write_label_sheet(str(path), [_job("https://example.com/1", "not remote (hybrid)", 0.1)])

    with open(path) as f:
        rows = list(csv.DictReader(f))
    assert rows == [{"should_pass": "", "company": "Acme", "title": "Frontend Engineer",
                     "location": "Remote", "url": "https://example.com/1", "note": ""}]
    with pytest.raises(FileExistsError):
        eval_ai_filter.write_label_sheet(str(path), [])


def _write_labels(path, rows: list[tuple[str, str]]) -> None:
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=eval_ai_filter.LABEL_COLUMNS)
        writer.writeheader()
        for should_pass, url in rows:
            writer.writerow({"should_pass": should_pass, "url": url})


def test_labels_accept_y_and_n_and_skip_blanks(tmp_path):
    path = tmp_path / "labels.csv"
    _write_labels(path, [("y", "a"), (" N ", "b"), ("", "c")])
    assert eval_ai_filter.load_labels(str(path)) == {"a": True, "b": False}


def test_labels_reject_anything_else(tmp_path):
    path = tmp_path / "labels.csv"
    _write_labels(path, [("maybe", "a")])
    with pytest.raises(ValueError, match="maybe"):
        eval_ai_filter.load_labels(str(path))


def test_compare_splits_both_kinds_of_mistake():
    labels = {"good": True, "bad": False, "missed": True, "leaked": False}
    verdicts = {"good": None, "bad": "not remote (onsite)", "missed": "stack fit (1.2/4)", "leaked": None}

    result = eval_ai_filter.compare(labels, verdicts)

    assert result.agreed == 2
    assert result.wrongly_passed == ["leaked"]
    assert result.wrongly_rejected == [("missed", "stack fit (1.2/4)")]


def test_replay_applies_the_current_rules_to_stored_answers(tmp_path):
    hybrid = {"choice": "hybrid", "confidence": 0.43, "type": "choice",
              "probabilities": {"hybrid": 0.43, "onsite": 0.22, "remote": 0.35}}
    with dedup.connect(str(tmp_path / "test.sqlite3")) as conn:
        for url, answers in (("remote", _answers()), ("hybrid", _answers(work_mode=hybrid))):
            dedup.save_details(conn, {**JOB, "url": url}, passed_filters=True)
            # Stored as a pass, as the old rules did: replay must not trust it.
            dedup.save_ai_filter(conn, url, None, json.dumps(answers), "gemini-decision-1")

        verdicts = eval_ai_filter.replay(conn, PREFS, {"remote": True, "hybrid": False})

    assert verdicts == {"remote": None, "hybrid": "not remote (hybrid)"}


def test_live_asks_again_without_touching_stored_verdicts(tmp_path, monkeypatch):
    with dedup.connect(str(tmp_path / "test.sqlite3")) as conn:
        dedup.save_details(conn, JOB, passed_filters=True)
        dedup.save_ai_filter(conn, JOB["url"], None, json.dumps(_answers()), "gemini-decision-1")
        monkeypatch.setattr("app.ai_filter.screen_one",
                            lambda client, questions, job: _answers(work_mode=_choice("onsite")))

        verdicts = eval_ai_filter.live(conn, None, {}, PREFS, {JOB["url"]: False})

        assert verdicts == {JOB["url"]: "not remote (onsite)"}
        stored = conn.execute("SELECT passed FROM ai_filter WHERE url = ?", (JOB["url"],)).fetchone()
        assert stored == (1,)
