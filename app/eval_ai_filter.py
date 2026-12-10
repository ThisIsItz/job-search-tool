"""Measures ai_filter.py against your own judgment, on a sample of jobs you
labeled by hand. Catches what unit tests can't: rules that run as coded but
keep jobs you don't want (or drop ones you do) on real postings.

The label sheet lives in data/ (gitignored): it holds real jobs and your
preferences. It doesn't show the filter's verdict, so you label blind; the
verdict is recomputed every time you compare.

Usage:
    python -m app.eval_ai_filter sample  # write the sheet; fill should_pass with y/n
    python -m app.eval_ai_filter replay  # free: current rules on the stored answers
    python -m app.eval_ai_filter live    # uses Gemini quota: asks again, for new questions or model

Replay after changing a threshold or rule in ai_filter.py; live after
changing the questions or the model. Neither writes to the database.
"""
import argparse
import csv
import json
import math
import os
import random
import sys
from dataclasses import dataclass, field

from app import ai_evaluate
from app import ai_filter
from app import dedup

LABELS_PATH = "data/eval/ai_filter_labels.csv"
LABEL_COLUMNS = ["should_pass", "company", "title", "location", "url", "note"]
YES, NO = "y", "n"
SAMPLE_SIZE = 100
# Fixed so the same database always gives the same sample.
SAMPLE_SEED = 42
STACK_FIT_MAX = len(ai_filter.STACK_FIT_LEVELS) - 1

# How far each rule's input is from its threshold, on a 0-1 scale. Keys are
# the start of the rejection reason that rule writes.
RULE_MARGINS = {
    "not remote": lambda a: abs(ai_filter.non_remote_mode(a["work_mode"])[1] - ai_filter.MIN_CONFIDENCE_TO_REJECT),
    "not hireable": lambda a: abs(a["hireable"]["noul"] - ai_filter.MAX_HIREABLE_PROBABILITY_TO_REJECT),
    "role type": lambda a: abs(a["role_type"]["confidence"] - ai_filter.MIN_CONFIDENCE_TO_REJECT),
    "seniority": lambda a: abs(a["seniority"]["confidence"] - ai_filter.MIN_CONFIDENCE_TO_REJECT),
    "stack fit": lambda a: abs(a["stack_fit"]["score"] - ai_filter.MIN_STACK_FIT_SCORE) / STACK_FIT_MAX,
    "requires a language": lambda a: abs(a["other_language_required"]["noul"]
                                         - ai_filter.MIN_LANGUAGE_PROBABILITY_TO_REJECT),
}
# Role type and seniority only come close to rejecting some jobs, so a pass is
# measured against the rules every job goes through.
RULES_EVERY_JOB_FACES = ("not remote", "not hireable", "stack fit", "requires a language")
PASS = "pass"


def rule_of(reason: str) -> str:
    return next(rule for rule in RULE_MARGINS if reason.startswith(rule))


def decision_margin(answers: dict, reason: str | None) -> float:
    """How close the verdict was to flipping: 0 is on the threshold."""
    rules = [rule_of(reason)] if reason else RULES_EVERY_JOB_FACES
    return min(RULE_MARGINS[rule](answers) for rule in rules)


def _allocate(capacity: dict[str, int], total: int) -> dict[str, int]:
    """Spreads total as evenly as capacity allows, one per part per round."""
    quota = dict.fromkeys(capacity, 0)
    while total > 0 and any(quota[part] < capacity[part] for part in capacity):
        for part in capacity:
            if total > 0 and quota[part] < capacity[part]:
                quota[part] += 1
                total -= 1
    return quota


def _pick_part(jobs: list[dict], count: int, rng: random.Random) -> list[dict]:
    """Half the jobs closest to flipping, half at random from the rest."""
    by_margin = sorted(jobs, key=lambda job: job["margin"])
    borderline_count = math.ceil(count / 2)
    rest = by_margin[borderline_count:]
    return by_margin[:borderline_count] + rng.sample(rest, count - borderline_count)


def pick_sample(jobs: list[dict], size: int, rng: random.Random) -> list[dict]:
    """Half passes, half rejections spread over the rules that rejected
    them. Each job needs `reason` (None for a pass) and `margin`."""
    parts: dict[str, list[dict]] = {}
    for job in jobs:
        parts.setdefault(rule_of(job["reason"]) if job["reason"] else PASS, []).append(job)
    passes = parts.pop(PASS, [])
    pass_count = min(size // 2, len(passes))
    quota = _allocate({rule: len(part) for rule, part in parts.items()}, size - pass_count)
    sample = _pick_part(passes, pass_count, rng)
    for rule, part in parts.items():
        sample += _pick_part(part, quota[rule], rng)
    rng.shuffle(sample)
    return sample


def write_label_sheet(path: str, jobs: list[dict]) -> None:
    if os.path.exists(path):
        raise FileExistsError(f"{path} already exists — it may hold your labels. Move it away to start over.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=LABEL_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for job in jobs:
            writer.writerow({**job, "should_pass": "", "note": ""})


def load_labels(path: str) -> dict[str, bool]:
    """url -> should it pass. Rows left blank aren't labeled yet."""
    labels = {}
    with open(path, newline="") as f:
        for line, row in enumerate(csv.DictReader(f), start=2):
            value = (row["should_pass"] or "").strip().lower()
            if not value:
                continue
            if value not in (YES, NO):
                raise ValueError(f"{path} line {line}: should_pass must be {YES} or {NO}, got {value!r}")
            labels[row["url"]] = value == YES
    return labels


@dataclass
class Comparison:
    agreed: int = 0
    wrongly_passed: list[str] = field(default_factory=list)
    wrongly_rejected: list[tuple[str, str]] = field(default_factory=list)


def compare(labels: dict[str, bool], verdicts: dict[str, str | None]) -> Comparison:
    """verdicts: url -> rejection reason, None for a pass."""
    result = Comparison()
    for url, should_pass in labels.items():
        reason = verdicts[url]
        if should_pass == (reason is None):
            result.agreed += 1
        elif should_pass:
            result.wrongly_rejected.append((url, reason))
        else:
            result.wrongly_passed.append(url)
    return result


def _labeled_jobs(conn, labels: dict[str, bool]) -> list[dict]:
    jobs = [job for job in dedup.get_screened_jobs(conn) if job["url"] in labels]
    missing = set(labels) - {job["url"] for job in jobs}
    if missing:
        raise ValueError(f"{len(missing)} labeled job(s) aren't screened in the database, e.g. {min(missing)}")
    return jobs


def replay(conn, prefs: ai_filter.Preferences, labels: dict[str, bool]) -> dict[str, str | None]:
    return {job["url"]: ai_filter.rejection_reason(json.loads(job["answers"]), prefs)
            for job in _labeled_jobs(conn, labels)}


def live(conn, client, questions: dict, prefs: ai_filter.Preferences,
         labels: dict[str, bool]) -> dict[str, str | None]:
    verdicts = {}
    jobs = _labeled_jobs(conn, labels)
    for i, job in enumerate(jobs, 1):
        print(f"[{i}/{len(jobs)}] {job['company']} — {job['title']}", file=sys.stderr)
        verdicts[job["url"]] = ai_filter.rejection_reason(ai_filter.screen_one(client, questions, job), prefs)
    return verdicts


def print_report(result: Comparison, labels: dict[str, bool], titles: dict[str, str]) -> None:
    total = len(labels)
    print(f"Agreed with you on {result.agreed}/{total} ({result.agreed / total:.0%}).")
    print(f"\nPassed but you'd reject ({len(result.wrongly_passed)} of {sum(not v for v in labels.values())}):")
    for url in result.wrongly_passed:
        print(f"  {titles[url]}\n    {url}")
    print(f"\nRejected but you'd keep ({len(result.wrongly_rejected)} of {sum(labels.values())}):")
    for url, reason in result.wrongly_rejected:
        print(f"  {titles[url]} — {reason}\n    {url}")


def sample_command(conn, prefs: ai_filter.Preferences) -> None:
    jobs = []
    for job in dedup.get_screened_jobs(conn):
        answers = json.loads(job["answers"])
        reason = ai_filter.rejection_reason(answers, prefs)
        jobs.append({**job, "reason": reason, "margin": decision_margin(answers, reason)})
    write_label_sheet(LABELS_PATH, pick_sample(jobs, SAMPLE_SIZE, random.Random(SAMPLE_SEED)))
    print(f"Wrote {LABELS_PATH}. Fill should_pass with {YES}/{NO} by your own criteria, then run replay.")


def main(command: str) -> None:
    profile = ai_evaluate.load_profile()
    prefs = ai_filter.load_preferences(profile)
    with dedup.connect() as conn:
        if command == "sample":
            sample_command(conn, prefs)
            return
        labels = load_labels(LABELS_PATH)
        if not labels:
            raise ValueError(f"No labels yet in {LABELS_PATH}: fill should_pass with {YES}/{NO}.")
        if command == "replay":
            verdicts = replay(conn, prefs, labels)
        else:
            questions = ai_filter.build_questions(ai_filter.load_stack(profile), prefs)
            verdicts = live(conn, ai_filter.make_client(), questions, prefs, labels)
        titles = {job["url"]: f"{job['company']} — {job['title']} ({job['location']})"
                  for job in _labeled_jobs(conn, labels)}
    print_report(compare(labels, verdicts), labels, titles)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["sample", "replay", "live"])
    args = parser.parse_args()
    try:
        main(args.command)
    except (RuntimeError, ValueError, FileExistsError) as e:
        sys.exit(str(e))
