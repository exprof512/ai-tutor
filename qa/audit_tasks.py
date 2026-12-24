"""QA audit: submit every catalog task through the real student API.

Checks: answer correctness for every task, wrong-answer handling, verification object,
answer-format handling, feedback/reference availability, and open-response behaviour.
Read-only with respect to content; creates a disposable QA user on the target backend.

    backend\\.venv\\Scripts\\python.exe qa\\audit_tasks.py
    EXAMTUTOR_BASE_URL=http://127.0.0.1:8000
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = os.environ.get("EXAMTUTOR_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API = BASE + "/api/v1"
OUT = ROOT / "data" / "audit"
OUT.mkdir(parents=True, exist_ok=True)
TASKS = json.loads((ROOT / "backend/content/tasks.json").read_text(encoding="utf-8"))
BY_ID = {str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://exam-tutor.local/tasks/{t['slug']}")): t for t in TASKS}


def main() -> int:
    run = f"{int(time.time())}_{uuid.uuid4().hex[:5]}"
    email = f"audit_{run}@example.com"
    password = "Password123!"
    c = httpx.Client(timeout=90.0, follow_redirects=True)
    issues: list[dict] = []
    rows: list[dict] = []

    def issue(slug: str, kind: str, detail: str, severity: str = "bug"):
        issues.append({"slug": slug, "kind": kind, "detail": detail, "severity": severity})
        print(f"ISSUE [{severity}] {slug}: {kind}: {detail}")

    r = c.post(API + "/auth/register", json={"email": email, "password": password, "display_name": "QA Audit"})
    if r.status_code != 201:
        print("register failed", r.status_code, r.text[:500])
        return 1
    auth = r.json()
    h = {"Authorization": f"Bearer {auth['access_token']}"}
    r = c.put(API + "/users/me/profile", headers=h, json={"exam_type": "oge", "subject_code": "math", "target_score": 24, "exam_date": "2027-06-09", "daily_minutes": 45})
    print("profile:", r.status_code)
    # lift catalog-attempt quota (PRO trial, mock billing) so all 31 tasks fit
    r = c.post(API + "/billing/checkout", headers=h, json={"plan_code": "pro", "period": "monthly"})
    print("checkout:", r.status_code, (r.json().get("subscription") or {}).get("status") if r.status_code == 200 else r.text[:200])

    r = c.get(API + "/tasks", headers=h, params={"size": 50})
    if r.status_code != 200:
        print("catalog failed", r.status_code, r.text[:500])
        return 1
    catalog = r.json()
    print("catalog total:", catalog.get("total"), "items:", len(catalog.get("items", [])))
    ids = [t["id"] for t in catalog["items"]]
    if len(ids) != len(TASKS):
        issue("catalog", "task_count", f"catalog={len(ids)} content={len(TASKS)}")
    missing = set(BY_ID) - set(ids)
    if missing:
        issue("catalog", "missing_tasks", ", ".join(sorted(missing)))

    for idx, tid in enumerate(ids, 1):
        t = BY_ID.get(tid)
        if t is None:
            issue("unknown", "extra_task", tid)
            continue
        slug = t["slug"]
        row = {"slug": slug, "exam": t["exam_type"], "number": t["exam_number"], "task_type": t["task_type"], "format": t["answer_format"]}
        d = c.get(API + f"/tasks/{tid}", headers=h)
        if d.status_code != 200:
            issue(slug, "task_detail", f"status={d.status_code} {d.text[:200]}")
            continue
        detail = d.json()
        for leak in ("correct_answer", "solution", "hint_ladder", "concept_explanation"):
            if leak in detail:
                issue(slug, "answer_leak", f"field {leak} present in TaskDetail")
        row["has_formula"] = detail.get("has_formula")
        row["detail_type"] = detail.get("task_type")
        row["detail_format"] = detail.get("answer_format")
        row["choices"] = len(detail.get("choices") or [])
        if detail.get("task_type") != t["task_type"]:
            issue(slug, "type_mismatch", f"detail={detail.get('task_type')} content={t['task_type']}")
        if detail.get("answer_format") != t["answer_format"]:
            issue(slug, "format_mismatch", f"detail={detail.get('answer_format')} content={t['answer_format']}")
        if t["answer_format"] == "choice":
            keys = {str(ch.get("key")) for ch in (detail.get("choices") or [])}
            if str(t["correct_answer"]) not in keys:
                issue(slug, "choice_answer_missing", f"key {t['correct_answer']} not in {keys}")
        if t.get("task_type") == "open_response" and t["answer_format"] in ("integer", "decimal"):
            row["open_response_note"] = "open_response: reasoning is required in a separate field; only final numeric answer is auto-checked, criteria are manual_review"

        # --- correct answer (as stored) ---
        correct_payload = {"answer": t["correct_answer"], "mode": "practice", "response_time_ms": 14000}
        if t.get("task_type") == "open_response":
            correct_payload["reasoning"] = t.get("solution") or "Решение приведено."
        r = c.post(API + f"/tasks/{tid}/attempts", headers=h, json=correct_payload)
        if r.status_code != 200:
            issue(slug, "correct_submit_failed", f"status={r.status_code} {r.text[:300]}")
            row["correct_status"] = r.status_code
            rows.append(row)
            continue
        ok = r.json()
        row["correct"] = ok.get("is_correct")
        ver = ok.get("verification")
        row["ver_method"] = (ver or {}).get("verification_method")
        row["ver_ok"] = (ver or {}).get("is_correct")
        row["ver_warnings"] = (ver or {}).get("warnings")
        if ok.get("is_correct") is not True:
            issue(slug, "correct_marked_wrong", f"answer={t['correct_answer']!r} result={ok.get('is_correct')} ver={ver}")
        if not isinstance(ver, dict):
            issue(slug, "missing_verification", "AttemptResult.verification is absent")
        else:
            if ver.get("is_correct") is not True:
                issue(slug, "verification_disagrees_on_correct", f"verification={ver.get('is_correct')} method={ver.get('verification_method')} warnings={ver.get('warnings')}")
            if not ver.get("verification_method"):
                issue(slug, "verification_method_missing", str(ver)[:200])
            dims = ver.get("dimensions") or {}
            if not all(k in dims for k in ("answer_correctness", "explanation_quality", "criteria_compliance")):
                issue(slug, "verification_dimensions_missing", str(dims)[:200])
        if not ok.get("correct_answer"):
            issue(slug, "no_reference_after_attempt", "correct_answer missing in AttemptResult")
        if not ok.get("solution"):
            issue(slug, "no_solution_after_attempt", "solution missing in AttemptResult")
        if t.get("task_type") == "open_response":
            row["reasoning_returned"] = bool(ok.get("reasoning"))
            crit = ((ver or {}).get("dimensions") or {}).get("criteria_compliance") or {}
            row["criteria_status"] = crit.get("status")
            if not ok.get("reasoning"):
                issue(slug, "reasoning_not_returned", "AttemptResult.reasoning is empty for open_response")
            if crit.get("status") != "manual_review":
                issue(slug, "open_response_criteria_not_manual", f"criteria_compliance.status={crit.get('status')}")

        # --- wrong answer ---
        if t["answer_format"] == "choice":
            keys = [str(ch.get("key")) for ch in (t.get("choices") or [])]
            wrong = next((k for k in keys if k != str(t["correct_answer"])), "9")
        elif t["answer_format"] in ("integer", "decimal"):
            wrong = "999999" if str(t["correct_answer"]) != "999999" else "0"
        else:
            wrong = "2;4" if slug == "oge-quadratic-roots" else "неверно"
        wrong_payload = {"answer": wrong, "mode": "practice", "response_time_ms": 12000}
        if t.get("task_type") == "open_response":
            wrong_payload["reasoning"] = "Черновик неверного решения."
        r2 = c.post(API + f"/tasks/{tid}/attempts", headers=h, json=wrong_payload)
        if r2.status_code != 200:
            issue(slug, "wrong_submit_failed", f"status={r2.status_code} {r2.text[:300]}")
        else:
            bad = r2.json()
            row["wrong"] = bad.get("is_correct")
            row["wrong_error_type"] = bad.get("error_type")
            if bad.get("is_correct") is not False:
                issue(slug, "wrong_marked_correct", f"wrong answer {wrong!r} accepted; ver={bad.get('verification')}")
            wv = bad.get("verification") or {}
            if wv.get("is_correct") is True and slug not in ("oge-quadratic-roots",):
                issue(slug, "verification_accepts_wrong", f"wrong {wrong!r} verification.is_correct=True method={wv.get('verification_method')}")
            if not bad.get("correct_answer"):
                issue(slug, "wrong_no_reference", "correct_answer missing after wrong attempt")

        rows.append(row)
        print(f"[{idx:02d}/{len(ids)}] {slug:24} correct={row.get('correct')} wrong={row.get('wrong')} ver={row.get('ver_method')}")

    # --- special probes for format handling and strictness ---
    probes = [
        ("oge-practice-02", "3.91", False, "rounded-to-tenths task must reject 3.91"),
        ("oge-practice-02", "3.89", False, "rounded-to-tenths task must reject 3.89"),
        ("oge-practice-02", "3.9", True, "correct rounded decimal"),
        ("oge-practice-02", "3,9", True, "comma decimal"),
        ("oge-numbers-01", "1,4", True, "comma decimal"),
        ("ege-equations-01", "−25", True, "unicode minus for log equation"),
        ("ege-equations-01", "-25", True, "ascii minus for log equation"),
        ("oge-quadratic-roots", "2; 3", True, "spaces in root list"),
        ("oge-quadratic-roots", "3;2", False, "roots in wrong order (task requires ascending)"),
        ("oge-quadratic-roots", "x=2; x=3", True, "x= root notation accepted programmatically"),
        ("oge-quadratic-roots", "2,3", False, "comma is decimal 2.3, not root separator"),
        ("oge-quadratic-roots", "2, 3", False, "comma+space is not allowed when semicolon required"),
        ("oge-quadratic-roots", "2;2;3", False, "duplicate root must be rejected"),
        ("oge-algebra-01", "25;25", False, "duplicate root for single-root equation"),
        ("oge-algebra-02", "15;15", False, "duplicate root for single-root equation"),
        ("oge-functions-01", "3 4 1", True, "text sequence with spaces"),
        ("oge-functions-01", "341", True, "text sequence"),
    ]
    by_slug = {t["slug"]: t for t in TASKS}
    probe_rows = []
    for slug, ans, expected, note in probes:
        t = by_slug[slug]
        tid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://exam-tutor.local/tasks/{slug}"))
        probe_payload = {"answer": ans, "mode": "practice", "response_time_ms": 15000}
        if t.get("task_type") == "open_response":
            probe_payload["reasoning"] = "Проверка формы итогового ответа."
        r = c.post(API + f"/tasks/{tid}/attempts", headers=h, json=probe_payload)
        if r.status_code != 200:
            probe_rows.append({"slug": slug, "answer": ans, "note": note, "expected": expected, "status": r.status_code, "text": r.text[:200]})
            print("PROBE", slug, repr(ans), r.status_code, r.text[:150])
            if expected is not None:
                issue(slug, "probe_http_error", f"{ans!r} expected is_correct={expected}, got HTTP {r.status_code}: {r.text[:200]}")
            continue
        p = r.json()
        pv = p.get("verification") or {}
        rec = {"slug": slug, "answer": ans, "note": note, "expected": expected, "is_correct": p.get("is_correct"), "ver_is_correct": pv.get("is_correct"), "method": pv.get("verification_method"), "warnings": pv.get("warnings"), "requires_manual_review": pv.get("requires_manual_review")}
        probe_rows.append(rec)
        print("PROBE", slug, repr(ans), "=>", rec["is_correct"], rec.get("method"))
        if p.get("is_correct") is not expected:
            issue(slug, "probe_wrong_verdict", f"answer {ans!r}: expected is_correct={expected}, got {p.get('is_correct')} (method={rec.get('method')}, warnings={rec.get('warnings')})")

    # --- open_response: separate reasoning + final numeric answer ---
    open_rows = []
    open_examples = {
        "oge-algebra-02": ("15", "Пусть второй экскаватор выполняет работу за x часов, тогда первый — за x−5. 1/(x−5)+1/x=1/6, x=15. Ответ: 15."),
        "oge-geometry-02": ("156", "BM=BN=4, AM=AK=9; BC=8, AD=18, AB=13; высота 12; S=156. Ответ: 156."),
        "ege-applied-02": ("12", "Сумма долгов 3 500 000; переплата 35 000r; 1 000 000+35 000r=1 420 000; r=12. Ответ: 12."),
        "ege-parameters-01": ("4", "g(x)=x^3-3x^2; экстремумы g(0)=0, g(2)=-4; a=0 или a=4; сумма 4. Ответ: 4."),
    }
    for slug, (final_answer, reasoning) in open_examples.items():
        tid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://exam-tutor.local/tasks/{slug}"))
        r = c.post(API + f"/tasks/{tid}/attempts", headers=h, json={"answer": final_answer, "reasoning": reasoning, "mode": "practice", "response_time_ms": 45000})
        rec = {"slug": slug, "status": r.status_code, "is_correct": (r.json().get("is_correct") if r.status_code == 200 else None), "feedback": (r.json().get("feedback") if r.status_code == 200 else r.text[:200]), "reasoning_returned": bool(r.json().get("reasoning")) if r.status_code == 200 else False, "answer": final_answer}
        open_rows.append(rec)
        print("OPEN_RESPONSE separate reasoning:", slug, "=>", rec["is_correct"], rec["feedback"])
        if r.status_code != 200 or rec["is_correct"] is not True:
            issue(slug, "open_response_reasoning_rejected", "correct reasoning + correct final answer was not accepted: " + str(rec))
        if r.status_code == 200 and not rec["reasoning_returned"]:
            issue(slug, "open_response_reasoning_not_returned", "AttemptResult.reasoning missing/empty")

    # without reasoning an open_response task must be rejected as validation error (422), no quota consumed
    tid = str(uuid.uuid5(uuid.NAMESPACE_URL, "https://exam-tutor.local/tasks/oge-algebra-02"))
    r = c.post(API + f"/tasks/{tid}/attempts", headers=h, json={"answer": "15", "mode": "practice", "response_time_ms": 45000})
    ok422 = (r.status_code == 422 and r.json().get("error", {}).get("code") == "validation_error")
    open_rows.append({"slug": "oge-algebra-02", "missing_reasoning_status": r.status_code, "expected_422": True})
    print("OPEN_RESPONSE without reasoning:", r.status_code, r.text[:180])
    if not ok422:
        issue("oge-algebra-02", "open_response_reasoning_not_required", f"POST without reasoning returned {r.status_code}: {r.text[:200]}")

    # a full solution placed only in `answer` is no longer the intended flow; without reasoning it is 422
    r = c.post(API + f"/tasks/{tid}/attempts", headers=h, json={"answer": open_examples["oge-algebra-02"][1], "mode": "practice", "response_time_ms": 45000})
    open_rows.append({"slug": "oge-algebra-02", "old_style_reasoning_in_answer_status": r.status_code})
    print("OPEN_RESPONSE old-style text in answer:", r.status_code, r.text[:120])
    if r.status_code == 200 and r.json().get("is_correct") is True:
        issue("oge-algebra-02", "old_style_still_required", "text-only answer accepted without reasoning field; check UI/field contract")

    summary = {
        "run": run,
        "base": BASE,
        "email": email,
        "rows": rows,
        "probes": probe_rows,
        "open_response": open_rows,
        "issues": issues,
    }
    (OUT / "task_audit.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + "=" * 72)
    print(f"tasks audited: {len(rows)}; issues: {len(issues)}")
    for i in issues:
        print(f" - [{i['severity']}] {i['slug']}: {i['kind']} — {i['detail'][:220]}")
    (OUT / "task_audit_summary.txt").write_text("\n".join(f"[{i['severity']}] {i['slug']}: {i['kind']} — {i['detail']}" for i in issues) + "\n", encoding="utf-8")
    return 0 if not issues else 2


if __name__ == "__main__":
    raise SystemExit(main())
