"""E2E v2: family/consent, history, adaptive diagnostics, verification, support/admin, billing.

Run against a migrated+seeded backend (host or Docker). Uses real HTTP; AI is whatever the
backend is configured with (DeepSeek on the acceptance stand). Reads local `.env` only for
admin test credentials; never prints secrets. Creates unique test users; does not delete them.

    backend\\.venv\\Scripts\\python.exe scripts\\smoke_e2e_v2.py
    set EXAMTUTOR_BASE_URL=http://127.0.0.1:8001
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = os.environ.get("EXAMTUTOR_BASE_URL", "http://127.0.0.1:8001").rstrip("/")
API = BASE + "/api/v1"
PASSWORD = "Password123!"
RUN = f"{int(time.time())}_{uuid.uuid4().hex[:5]}"


def task_id_for(slug: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://exam-tutor.local/tasks/{slug}"))


def load_admin_creds() -> tuple[str | None, str | None]:
    email, pw = os.environ.get("ADMIN_EMAIL"), os.environ.get("ADMIN_PASSWORD")
    if email and pw:
        return email, pw
    for name in (".env", ".env.docker"):
        p = ROOT / name
        if not p.exists():
            continue
        vals = {}
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
        if email is None:
            email = vals.get("ADMIN_EMAIL") or None
        if pw is None:
            pw = vals.get("ADMIN_PASSWORD") or None
        if email and pw:
            return email, pw
    return email, pw


def main() -> int:
    tasks = json.loads((ROOT / "backend/content/tasks.json").read_text(encoding="utf-8"))
    by_id = {task_id_for(t["slug"]): t for t in tasks}
    by_slug = {t["slug"]: t for t in tasks}
    failures: list[str] = []
    c = httpx.Client(timeout=90.0, follow_redirects=True)

    def check(name: str, cond: bool, detail: str = "") -> bool:
        print(("PASS " if cond else "FAIL ") + name + (f" — {str(detail)[:500]}" if detail and not cond else ""))
        if not cond:
            failures.append(name)
        return bool(cond)

    def j(r):
        try:
            return r.json()
        except Exception:
            return {"_text": r.text[:500]}

    def bearer(token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    def register(email: str, name: str, role: str | None = None) -> tuple[dict | None, dict]:
        body = {"email": email, "password": PASSWORD, "display_name": name}
        if role is not None:
            body["role"] = role
        r = c.post(API + "/auth/register", json=body)
        if r.status_code != 201:
            print("register failed:", email, role, r.status_code, r.text[:500])
            return None, {}
        data = r.json()
        return data, bearer(data["access_token"])

    def put_profile(h: dict) -> None:
        r = c.put(
            API + "/users/me/profile",
            headers=h,
            json={
                "exam_type": "oge",
                "subject_code": "math",
                "target_score": 24,
                "exam_date": "2027-06-09",
                "daily_minutes": 45,
            },
        )
        check("profile saved", r.status_code == 200, r.text[:300])

    def wrong_answer(task: dict) -> str:
        correct = str(task["correct_answer"])
        choices = task.get("choices")
        if isinstance(choices, list) and choices:
            keys = [str(ch["key"]) for ch in choices]
            return next((k for k in keys if k != correct), "999999")
        return "999999" if correct != "999999" else "0"

    def run_diagnostic(h: dict, label: str, *, mode: str = "mostly_correct") -> tuple[str | None, dict | None, list[str]]:
        r = c.post(API + "/diagnostics/start", headers=h, json={"exam_type": "oge", "subject_code": "math"})
        if r.status_code != 201:
            check(f"{label}: diagnostic start 201", False, r.text[:500])
            return None, None, []
        state = r.json()
        diag_id = state["id"]
        order: list[str] = []
        result = None
        for i in range(15):
            if state.get("status") != "in_progress":
                result = state.get("result")
                break
            q = state["current_question"]
            task = by_id[q["task_id"]]
            order.append(task["slug"])
            if mode == "all_wrong":
                ans = wrong_answer(task)
            elif mode == "mostly_correct":
                ans = wrong_answer(task) if i in (2, 5) else str(task["correct_answer"])
            else:
                ans = str(task["correct_answer"])
            r = c.post(
                API + f"/diagnostics/{diag_id}/answer",
                headers=h,
                json={"task_id": q["task_id"], "answer": ans, "response_time_ms": 12000 + i * 700},
            )
            if r.status_code != 200:
                check(f"{label}: answer {i+1}", False, r.text[:400])
                break
            a = r.json()
            if a.get("status") == "completed":
                result = a.get("result")
                state = {"status": "completed"}
                break
            state = {"status": "in_progress", "current_question": a.get("next_question")}
        print(f"{label}: answered={len(order)} order={order} result_keys={sorted((result or {}).keys())[:12]}")
        check(f"{label}: diagnostic completed with result", result is not None, str(state)[:300])
        return diag_id, result, order

    # ------------------------------------------------------------------ health
    r = c.get(BASE + "/readyz")
    check("readyz 200", r.status_code == 200, r.text[:300])
    print("readyz:", r.text[:300])

    # ------------------------------------------------------------------ users
    student_email = f"v2_student_{RUN}@example.com"
    parent_email = f"v2_parent_{RUN}@example.com"
    foreign_email = f"v2_foreign_{RUN}@example.com"
    probe_email = f"v2_probe_{RUN}@example.com"
    billing_email = f"v2_billing_{RUN}@example.com"
    s_auth, hs = register(student_email, "Ученица v2", "student")
    p_auth, hp = register(parent_email, "Родитель v2", "parent")
    f_auth, hf = register(foreign_email, "Чужой родитель", "parent")
    probe_auth, hprobe = register(probe_email, "Ученик probe", "student")
    b_auth, hb = register(billing_email, "Биллинг v2", "student")
    if not (s_auth and p_auth and f_auth and probe_auth and b_auth):
        return 1
    student_id, parent_id = s_auth["user"]["id"], p_auth["user"]["id"]
    check("student role in register response", s_auth["user"].get("role") == "student", str(s_auth["user"].get("role")))
    check("parent role in register response", p_auth["user"].get("role") == "parent", str(p_auth["user"].get("role")))
    r = c.get(API + "/users/me", headers=hp)
    check("parent /users/me works, no profile", r.status_code == 200 and r.json().get("profile") is None, r.text[:300])
    r = c.put(API + "/users/me/profile", headers=hp, json={"exam_type": "oge", "subject_code": "math", "target_score": 24, "exam_date": "2027-06-09", "daily_minutes": 45})
    check("parent cannot save student profile (403)", r.status_code == 403, f"{r.status_code} {r.text[:200]}")
    r = c.post(API + "/auth/register", json={"email": f"admin_try_{RUN}@example.com", "password": PASSWORD, "display_name": "x", "role": "admin"})
    check("admin self-registration rejected (422)", r.status_code == 422, f"{r.status_code} {r.text[:200]}")

    # --------------------------------------------------------- family linking
    r = c.post(API + "/family/link-requests", headers=hp, json={"student_email": student_email, "share_history": True})
    link = j(r)
    link_id = link.get("id")
    check("parent link request 201", r.status_code == 201 and bool(link_id), f"{r.status_code} {r.text[:400]}")
    if not link_id:
        return 1
    r = c.get(API + "/family/link-requests", headers=hs)
    reqs = j(r)
    req_items = reqs.get("items") or reqs.get("requests") or []
    check("student sees incoming link request", r.status_code == 200 and any(x.get("id") == link_id for x in req_items), r.text[:400])
    r = c.get(API + "/family/children", headers=hp)
    children_before = j(r)
    check("parent has no active child before consent", r.status_code == 200 and not children_before.get("items"), r.text[:300])
    r = c.get(API + f"/family/children/{student_id}/overview", headers=hp)
    check("parent overview blocked before consent (404)", r.status_code == 404, f"{r.status_code} {r.text[:200]}")
    r = c.post(API + f"/family/link-requests/{link_id}/respond", headers=hp, json={"accept": True})
    check("parent cannot accept own request", r.status_code in (403, 404, 409), f"{r.status_code} {r.text[:200]}")
    r = c.post(API + f"/family/link-requests/{link_id}/respond", headers=hs, json={"accept": True, "share_history": True})
    resp = j(r)
    check("student accepts link → active", r.status_code == 200 and resp.get("status") == "active", f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/family/children", headers=hp)
    ch = j(r)
    items = ch.get("items") or ch.get("children") or []
    check("parent sees linked child", r.status_code == 200 and any(x.get("student", {}).get("id") == student_id for x in items), r.text[:500])
    r = c.get(API + f"/family/children/{student_id}/overview", headers=hf)
    check("foreign parent cannot read child (404)", r.status_code == 404, f"{r.status_code} {r.text[:200]}")
    r = c.get(API + "/family/links", headers=hs)
    links_data = j(r)
    check("student sees linked parent in /family/links", r.status_code == 200 and any(l.get("id") == link_id for l in links_data.get("links", [])), r.text[:300])

    # --------------------------------------------------------- diagnostics
    put_profile(hs)
    put_profile(hprobe)
    diag_id, diag_result, order_a = run_diagnostic(hs, "diagnostic A (2 wrong)")
    if diag_result:
        check("diagnostic: strengths present", bool(diag_result.get("strengths")), str(diag_result.get("strengths")))
        # Одна-две случайные ошибки не обязаны делать тему «слабой» (принцип: не считать
        # единичную ошибку отсутствием знаний). Слабые темы проверяем на all-wrong ниже.
        check("diagnostic: weaknesses list is present (may be empty for one-off errors)", isinstance(diag_result.get("weaknesses"), list), str(diag_result.get("weaknesses")))
        check("diagnostic: overall_level present", diag_result.get("overall_level") in ("low", "medium", "high"), str(diag_result.get("overall_level")))
        check("diagnostic: skills breakdown present", bool(diag_result.get("skills")), str(type(diag_result.get("skills"))))
        check("diagnostic: critical_gaps list", isinstance(diag_result.get("critical_gaps"), list), str(diag_result.get("critical_gaps")))
        check("diagnostic: recommended_topic_order", isinstance(diag_result.get("recommended_topic_order"), list) and len(diag_result.get("recommended_topic_order") or []) > 0, str(diag_result.get("recommended_topic_order"))[:200])
        check("diagnostic: recommended_sessions_per_week", isinstance(diag_result.get("recommended_sessions_per_week"), int), str(diag_result.get("recommended_sessions_per_week")))
        check("diagnostic: stop_reason present", bool(diag_result.get("stop_reason")), str(diag_result.get("stop_reason")))
        check("diagnostic: no predicted exam score", not any("predict" in k for k in diag_result.keys()), str(diag_result.keys()))
    r = c.post(API + "/diagnostics/start", headers=hs, json={"exam_type": "oge", "subject_code": "math"})
    err = j(r)
    check("FREE diagnostic quota: second start → 402 quota_exceeded", r.status_code == 402 and err.get("error", {}).get("code") == "quota_exceeded", f"{r.status_code} {r.text[:400]}")
    check("quota error has friendly message + upgrade flag", "Обнов" in err.get("error", {}).get("message", "") or "лимит" in err.get("error", {}).get("message", "").lower() or err.get("error", {}).get("details", {}).get("upgrade_required") is True, r.text[:400])
    probe_diag_id, probe_result, order_probe = run_diagnostic(hprobe, "diagnostic B (all wrong)", mode="all_wrong")
    check("adaptive diagnostics: different answer pattern → different item sequence", bool(order_a) and order_a[:4] != order_probe[:4], f"A={order_a[:5]} B={order_probe[:5]}")
    if probe_result:
        check("probe all-wrong result has weaknesses/critical gaps", bool(probe_result.get("weaknesses")) or bool(probe_result.get("critical_gaps")), str(probe_result.get("weaknesses"))[:200])

    # ---------------------------------------------------- parent overview/report
    r = c.get(API + f"/family/children/{student_id}/overview", headers=hp)
    ov = j(r)
    check("parent overview 200", r.status_code == 200, r.text[:300])
    if r.status_code == 200:
        check("overview includes latest diagnostic + plan", bool(ov.get("latest_diagnostic")) and bool(ov.get("plan")), str(ov.keys()))
        check("overview has progress/readiness", ov.get("summary") is not None and ov.get("readiness") is not None, str(ov.keys()))
    r = c.get(API + f"/family/children/{student_id}/diagnostics", headers=hp)
    dl = j(r)
    check("parent lists child diagnostics", r.status_code == 200 and bool(dl.get("items")), r.text[:300])
    r = c.get(API + f"/family/children/{student_id}/diagnostics/{diag_id}", headers=hp)
    check("parent reads full diagnostic result", r.status_code == 200 and "topics" in j(r), f"{r.status_code} {r.text[:300]}")
    r = c.get(API + f"/family/children/{student_id}/plan", headers=hp)
    check("parent reads child plan", r.status_code == 200 and bool(j(r).get("items")), f"{r.status_code} {r.text[:300]}")
    r = c.get(API + f"/family/children/{student_id}/report", headers=hp, params={"days": 30})
    rep = j(r)
    check("parent report 200 (FREE/basic)", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
    if r.status_code == 200:
        check("parent report has summary + activity + recommendations", "summary" in rep and "activity_by_day" in rep and "recommendations" in rep, str(rep.keys()))
        check("parent FREE report extended=false", rep.get("extended") is False, str(rep.get("extended")))
    r = c.get(API + f"/family/children/{student_id}/mistakes", headers=hp)
    check("parent reads child mistakes", r.status_code == 200, f"{r.status_code} {r.text[:300]}")

    # ------------------------------------------------- verification attempts
    quad = by_slug.get("oge-quadratic-roots")
    check("content has oge-quadratic-roots task", quad is not None, "missing")
    quad_id = task_id_for("oge-quadratic-roots") if quad else None
    if quad and quad_id:
        r = c.post(API + f"/tasks/{quad_id}/attempts", headers=hs, json={"answer": "x=2; x=3", "mode": "practice", "response_time_ms": 31000})
        att = j(r)
        check("quadratic: valid alternate form accepted", r.status_code == 200 and att.get("is_correct") is True, f"{r.status_code} {r.text[:500]}")
        ver = att.get("verification") if isinstance(att, dict) else None
        check("quadratic: verification object present", isinstance(ver, dict), str(att.keys())[:300])
        if isinstance(ver, dict):
            print("quadratic verification:", {k: ver.get(k) for k in ("is_correct", "verification_method", "verification_level", "status_label", "confidence", "requires_manual_review")})
            check("quadratic: verified programmatically via SymPy", ver.get("verification_method") == "programmatic" and ver.get("is_correct") is True, str(ver)[:400])
            check("quadratic: dimensions separate answer/explanation/criteria", all(k in ver.get("dimensions", {}) for k in ("answer_correctness", "explanation_quality", "criteria_compliance")), str(ver.get("dimensions", {}).keys()))
        # wrong/incomplete set
        r = c.post(API + f"/tasks/{quad_id}/attempts", headers=hs, json={"answer": "2", "mode": "practice", "response_time_ms": 22000})
        bad = j(r)
        check("quadratic: incomplete root set rejected", r.status_code == 200 and bad.get("is_correct") is False, f"{r.status_code} {r.text[:400]}")
        if isinstance(bad.get("verification"), dict):
            print("quadratic wrong verification:", {k: bad["verification"].get(k) for k in ("is_correct", "verification_method", "status_label", "confidence", "warnings")})
            check("quadratic wrong: warnings or manual flag present", bool(bad["verification"].get("warnings")) or bad["verification"].get("requires_manual_review") is True, str(bad.get("verification"))[:300])

    # standalone attempt for history and verification
    t_num = by_slug["oge-numbers-01"]
    r = c.post(API + f"/tasks/{task_id_for('oge-numbers-01')}/attempts", headers=hs, json={"answer": "1.4", "mode": "exam", "response_time_ms": 18000})
    an = j(r)
    check("standalone attempt with verification 200", r.status_code == 200 and an.get("is_correct") is True and isinstance(an.get("verification"), dict), f"{r.status_code} {r.text[:400]}")

    # --------------------------------------------------------------- tutor live
    r = c.post(API + "/tutor/sessions", headers=hs, json={"task_id": task_id_for("oge-numbers-01"), "mode": "learning"})
    sess = j(r)
    sid = sess.get("id")
    check("tutor session created (live DeepSeek)", r.status_code == 201 and bool(sid), f"{r.status_code} {r.text[:500]}")
    solved_msg = None
    if sid:
        w = sess["messages"][-1]
        print("tutor welcome:", w["content"][:160].replace("\n", " "), "|", {k: w.get(k) for k in ("model", "prompt_version", "provider")})
        check("welcome has model/prompt metadata", bool(w.get("model")) and bool(w.get("prompt_version")), str({k: w.get(k) for k in ("model", "prompt_version", "provider")}))
        check("welcome has verification object", isinstance(w.get("verification"), dict), str(w.get("verification"))[:200])
        r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=hs, json={"action": "message", "content": "2", "response_time_ms": 9000})
        s = j(r)
        wrong_msg = s.get("messages", [{}])[-1]
        check("tutor wrong answer 200", r.status_code == 200 and s.get("attempts") == 1, f"{r.status_code} {r.text[:500]}")
        check("evaluated tutor message carries verification", isinstance(wrong_msg.get("verification"), dict), str(wrong_msg.keys())[:250])
        r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=hs, json={"action": "hint", "response_time_ms": 3000})
        s = j(r)
        hint_msg = s.get("messages", [{}])[-1]
        check("tutor hint 200", r.status_code == 200 and s.get("hints_used", 0) >= 1, f"{r.status_code} {r.text[:400]}")
        check("hint labelled as verified source (not 100% AI)", isinstance(hint_msg.get("verification"), dict) and hint_msg["verification"].get("verification_method") in ("rule_based", "reference_answer"), str(hint_msg.get("verification"))[:300])
        r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=hs, json={"action": "explain", "response_time_ms": 3000})
        s = j(r)
        explain_msg = s.get("messages", [{}])[-1]
        check("tutor explain 200", r.status_code == 200, f"{r.status_code} {r.text[:400]}")
        check("explanation verification exists and is not falsely 100%", isinstance(explain_msg.get("verification"), dict) and float(explain_msg["verification"].get("confidence") or 0) < 1.0, str(explain_msg.get("verification"))[:300])
        r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=hs, json={"action": "message", "content": "1.4", "response_time_ms": 11000})
        s = j(r)
        solved_msg = s.get("messages", [{}])[-1]
        check("tutor solved with correct answer", r.status_code == 200 and s.get("status") == "solved" and s.get("progress") == 100, f"{r.status_code} {r.text[:500]}")
        check("solved message metadata + verification present", bool(solved_msg.get("model")) and bool(solved_msg.get("prompt_version")) and isinstance(solved_msg.get("verification"), dict), str({k: solved_msg.get(k) for k in ("model", "prompt_version", "verification")})[:400])
        print("solved model/prompt:", solved_msg.get("provider"), solved_msg.get("model"), solved_msg.get("prompt_version"), "| verification:", {k: (solved_msg.get("verification") or {}).get(k) for k in ("verification_method", "status_label", "confidence")})

    # ------------------------------------------------------------ parent history
    r = c.patch(API + f"/family/links/{link_id}/permissions", headers=hs, json={"view_tutor_history": False})
    check("student can hide history from parent", r.status_code == 200 and j(r).get("permissions", {}).get("view_tutor_history") is False, f"{r.status_code} {r.text[:300]}")
    r = c.get(API + f"/family/children/{student_id}/history", headers=hp)
    check("parent history hidden → 403 permission_denied", r.status_code == 403 and j(r).get("error", {}).get("code") == "permission_denied", f"{r.status_code} {r.text[:300]}")
    r = c.patch(API + f"/family/links/{link_id}/permissions", headers=hs, json={"view_tutor_history": True})
    check("student re-enables history sharing", r.status_code == 200 and j(r).get("permissions", {}).get("view_tutor_history") is True, r.text[:300])
    r = c.get(API + f"/family/children/{student_id}/history", headers=hp, params={"limit": 50})
    ph = j(r)
    ph_items = ph.get("items", []) if r.status_code == 200 else []
    check("parent sees child history", r.status_code == 200 and bool(ph_items), f"{r.status_code} {r.text[:300]}")
    tutor_items = [x for x in ph_items if x.get("activity_type") == "tutor_session" and x.get("id") == sid]
    check("parent history includes tutor session", bool(tutor_items), str([(x.get("activity_type"), x.get("id")) for x in ph_items[:5]]))
    if sid:
        r = c.get(API + f"/family/children/{student_id}/history/tutor_session/{sid}", headers=hp)
        hd = j(r)
        check("parent opens full tutor lesson", r.status_code == 200 and hd.get("activity_type") == "tutor_session", f"{r.status_code} {r.text[:400]}")
        if r.status_code == 200:
            msgs = hd.get("messages") or []
            check("lesson detail: chronological messages with hints/attempts/sources/model", len(msgs) >= 4 and bool(hd.get("attempts")) and any(m.get("kind") == "hint" for m in msgs) and any(m.get("verification") for m in msgs), f"messages={len(msgs)} attempts={len(hd.get('attempts') or [])} keys={list(hd.keys())[:25]}")
            check("lesson detail: model/prompt versions exposed", bool(hd.get("model")) and bool(hd.get("prompt_version")), str({k: hd.get(k) for k in ("model", "prompt_version", "provider")}))
            roles = [m.get("role") for m in msgs]
            check("lesson detail messages have user/assistant roles", "user" in roles and "assistant" in roles, str(roles))
            print("lesson detail: msgs", len(msgs), "attempts", len(hd.get("attempts") or []), "model", hd.get("model"), "prompt", hd.get("prompt_version"), "keys", sorted(hd.keys())[:20])
    # parent report after FAMILY subscription is checked later; student own history + filters
    r = c.get(API + "/history", headers=hs, params={"activity_type": "tutor", "limit": 20})
    sh = j(r)
    check("student history list + type filter", r.status_code == 200 and any(x.get("activity_type") == "tutor_session" for x in sh.get("items", [])), f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/history", headers=hs, params={"activity_type": "task_attempt", "limit": 20})
    check("student history task_attempt filter", r.status_code == 200 and any(x.get("activity_type") == "task_attempt" for x in j(r).get("items", [])), f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/history", headers=hs, params={"q": "Числа", "limit": 20})
    check("student history search q", r.status_code == 200 and len(j(r).get("items", [])) > 0, f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/history", headers=hs, params={"result": "correct", "limit": 50})
    check("student history result filter", r.status_code == 200 and all(x.get("result") in ("correct", "solved") for x in j(r).get("items", [])), f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/mistakes", headers=hs)
    check("student mistakes list 200", r.status_code == 200, f"{r.status_code} {r.text[:300]}")

    # ------------------------------------------------------------ AI error report
    r = c.post(API + "/ai-reports", headers=hs, json={"tutor_session_id": sid, "tutor_message_id": solved_msg.get("id") if solved_msg else None, "description": "E2E: проверка жалобы на ответ AI"})
    ar = j(r)
    ai_ticket_id = (ar.get("ticket") or {}).get("id") or ar.get("ticket_id")
    ai_ticket_number = (ar.get("ticket") or {}).get("ticket_number") or ar.get("ticket_number")
    ai_report = ar.get("report") or ar.get("ai_report") or {}
    check("AI error report 201 creates ticket", r.status_code == 201 and bool(ai_ticket_id or ai_ticket_number), f"{r.status_code} {r.text[:600]}")
    print("ai report:", {k: ar.get(k) for k in ar.keys() if k not in ("ticket", "report")}, "| report keys", list(ai_report.keys())[:12])
    r = c.get(API + "/ai-reports/mine", headers=hs)
    check("my AI reports list 200", r.status_code == 200 and bool(j(r).get("items")), f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/support/tickets", headers=hs, params={"limit": 50})
    tl = j(r)
    check("AI report ticket visible in my tickets", r.status_code == 200 and any(t.get("category") == "ai_answer" for t in tl.get("items", [])), f"{r.status_code} {r.text[:300]}")
    ai_ticket_id = ai_ticket_id or next((t["id"] for t in tl.get("items", []) if t.get("category") == "ai_answer"), None)
    if ai_ticket_id:
        r = c.get(API + f"/support/tickets/{ai_ticket_id}", headers=hs)
        det = j(r)
        ctx = det.get("ai_error_report") or det.get("ai_context") or det.get("context") or det.get("ai_report")
        check("AI ticket detail includes auto context", r.status_code == 200 and bool(ctx), f"{r.status_code} keys={list(det.keys())[:30]} {r.text[:350]}")
        if ctx:
            check("AI ticket context has message/model/prompt/time", bool(ctx.get("message_text")) and bool(ctx.get("model")) and bool(ctx.get("prompt_version")), str(list(ctx.keys()))[:300])

    # -------------------------------------------------------- support & reviews
    r = c.post(API + "/reviews", headers=hs, json={"rating": 5, "text": "E2E v2: удобное приложение для подготовки"})
    review = j(r)
    review_id = review.get("id")
    check("app review created", r.status_code == 201 and bool(review_id), f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/reviews/mine", headers=hs)
    check("my reviews list", r.status_code == 200 and any(x.get("id") == review_id for x in j(r).get("items", [])), f"{r.status_code} {r.text[:300]}")
    r = c.post(API + "/feedback", headers=hs, json={"category": "suggestion", "message": "E2E v2: добавить тренажёр по геометрии", "rating": 5})
    fb = j(r)
    fb_id = fb.get("id")
    check("feedback created", r.status_code == 201 and bool(fb_id), f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/feedback/mine", headers=hs)
    check("my feedback list", r.status_code == 200 and any(x.get("id") == fb_id for x in j(r).get("items", [])), f"{r.status_code} {r.text[:300]}")
    r = c.post(API + "/support/tickets", headers=hs, json={"category": "technical", "subject": "E2E v2: проверка поддержки", "message": "Не отображается график прогресса на тестовом устройстве. Прошу помочь."})
    tk = j(r)
    tk_id = tk.get("id")
    tk_number = tk.get("ticket_number")
    check("support ticket created with number", r.status_code == 201 and bool(tk_id) and bool(tk_number), f"{r.status_code} {r.text[:300]}")
    r = c.post(API + f"/support/tickets/{tk_id}/messages", headers=hs, json={"message": "Дополняю: проблема сохраняется после перезапуска."})
    check("user reply to ticket", r.status_code == 201, f"{r.status_code} {r.text[:300]}")
    r = c.get(API + "/support/tickets", headers=hs, params={"limit": 50})
    check("my tickets list includes ticket", r.status_code == 200 and any(t.get("id") == tk_id for t in j(r).get("items", [])), f"{r.status_code} {r.text[:300]}")
    meta = c.get(API + "/support/meta", headers=hs)
    check("support meta 200", meta.status_code == 200, meta.text[:200])

    # ------------------------------------------------------------------ admin
    admin_email, admin_pw = load_admin_creds()
    check("admin credentials available from env/.env", bool(admin_email and admin_pw), "set ADMIN_EMAIL/ADMIN_PASSWORD")
    ha = None
    if admin_email and admin_pw:
        r = c.post(API + "/admin/auth/login", json={"email": admin_email, "password": admin_pw})
        ad = j(r)
        ha = bearer(ad["access_token"]) if r.status_code == 200 and ad.get("access_token") else None
        check("admin login 200", bool(ha), f"{r.status_code} {r.text[:250]}")
        if ha:
            r = c.get(API + "/admin/me", headers=ha)
            check("admin /me 200 with role", r.status_code == 200 and bool(j(r).get("role")), f"{r.status_code} {r.text[:200]}")
            r = c.get(API + "/admin/me", headers=hs)
            check("student token rejected by admin API", r.status_code in (401, 403), f"{r.status_code}")
            r = c.get(API + "/admin/tickets", headers=ha, params={"limit": 50})
            adm_tickets = j(r)
            items = adm_tickets.get("items", []) if isinstance(adm_tickets, dict) else []
            check("admin sees tickets list", r.status_code == 200 and len(items) >= 1, f"{r.status_code} {r.text[:300]}")
            r = c.get(API + f"/admin/tickets/{tk_id}", headers=ha)
            check("admin opens ticket detail", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
            r = c.post(API + f"/admin/tickets/{tk_id}/messages", headers=ha, json={"message": "Здравствуйте! Передали проблему в разработку, проверьте после обновления.", "status": "waiting_user"})
            check("admin replies to ticket", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
            r = c.patch(API + f"/admin/tickets/{tk_id}", headers=ha, json={"status": "resolved"})
            check("admin changes ticket status to resolved", r.status_code == 200 and (j(r).get("status") == "resolved" or j(r).get("ticket", {}).get("status") == "resolved"), f"{r.status_code} {r.text[:300]}")
            r = c.get(API + f"/support/tickets/{tk_id}", headers=hs)
            td = j(r)
            check("user sees admin reply + resolved status", r.status_code == 200 and td.get("status") == "resolved" and any(m.get("author_role") == "admin" for m in td.get("messages", [])), f"{r.status_code} {r.text[:300]}")
            r = c.get(API + "/notifications", headers=hs)
            notif = j(r)
            check("user notified about support reply", r.status_code == 200 and any(n.get("type") == "ticket_reply" for n in notif.get("items", [])), f"{r.status_code} {r.text[:300]}")
            r = c.get(API + "/admin/reviews", headers=ha, params={"limit": 50})
            items = j(r).get("items", []) if r.status_code == 200 else []
            check("admin sees app reviews", r.status_code == 200 and any(x.get("id") == review_id for x in items), f"{r.status_code} {r.text[:300]}")
            r = c.patch(API + f"/admin/reviews/{review_id}", headers=ha, json={"status": "hidden", "moderation_note": "E2E moderation"})
            check("admin moderates review", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
            r = c.patch(API + f"/admin/reviews/{review_id}", headers=ha, json={"status": "published"})
            r = c.get(API + "/admin/feedback", headers=ha, params={"limit": 50})
            items = j(r).get("items", []) if r.status_code == 200 else []
            check("admin sees feedback", r.status_code == 200 and any(x.get("id") == fb_id for x in items), f"{r.status_code} {r.text[:300]}")
            r = c.patch(API + f"/admin/feedback/{fb_id}", headers=ha, json={"status": "reviewed", "admin_note": "E2E reviewed"})
            check("admin processes feedback", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
            r = c.get(API + "/admin/ai-reports", headers=ha, params={"limit": 50})
            items = j(r).get("items", []) if r.status_code == 200 else []
            check("admin sees AI complaints", r.status_code == 200 and len(items) >= 1, f"{r.status_code} {r.text[:300]}")
            if items:
                ar_id = items[0]["id"]
                r = c.patch(API + f"/admin/ai-reports/{ar_id}", headers=ha, json={"status": "reviewed", "admin_note": "E2E reviewed"})
                check("admin processes AI complaint", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
            r = c.get(API + "/admin/quality-events", headers=ha, params={"limit": 50})
            qe = j(r)
            check("admin quality events list 200", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
            print("quality events:", len(qe.get("items", [])) if isinstance(qe, dict) else "?", [(x.get("event_type"), x.get("status")) for x in (qe.get("items", []) if isinstance(qe, dict) else [])][:6])
            r = c.get(API + "/admin/verification/results", headers=ha, params={"limit": 50})
            vr = j(r)
            v_items = vr.get("items", []) if isinstance(vr, dict) else (vr if isinstance(vr, list) else [])
            check("admin verification results list 200", r.status_code == 200 and len(v_items) >= 1, f"{r.status_code} {r.text[:300]}")
            quad_vr = [x for x in v_items if quad_id and x.get("task_id") == quad_id]
            if quad_vr:
                vid = quad_vr[0]["id"]
                r = c.post(API + f"/admin/verification/results/{vid}/review", headers=ha, json={"is_correct": True, "note": "E2E manual review: корни 2 и 3 подтверждены"})
                check("admin manual verification review", r.status_code == 200 and (j(r).get("verification_method") == "manual_review" or j(r).get("result", {}).get("verification_method") == "manual_review"), f"{r.status_code} {r.text[:400]}")
            r = c.get(API + "/admin/audit-logs", headers=ha, params={"limit": 50})
            audit = j(r)
            a_items = audit.get("items", []) if isinstance(audit, dict) else []
            check("admin audit log records mutations", r.status_code == 200 and len(a_items) >= 1, f"{r.status_code} {r.text[:300]}")
            r = c.get(API + "/admin/analytics/overview", headers=ha)
            ov2 = j(r)
            check("admin analytics overview 200", r.status_code == 200 and "users" in ov2, f"{r.status_code} {keys_of(ov2) if False else r.text[:300]}")
            r = c.get(API + "/admin/analytics/economics", headers=ha, params={"days": 30})
            econ = j(r)
            check("admin economics analytics 200", r.status_code == 200 and ("ai" in econ or "ai_usage" in econ or "summary" in econ or "totals" in econ), f"{r.status_code} {r.text[:300]}")
            if r.status_code == 200:
                print("economics keys:", sorted(econ.keys())[:20])
            r = c.get(API + "/admin/tickets/export", headers=ha)
            check("admin CSV export tickets", r.status_code == 200 and "text/csv" in r.headers.get("content-type", ""), f"{r.status_code} {r.headers.get('content-type')} {r.text[:120]}")
            r = c.get(API + "/admin/materials/tasks", headers=ha, params={"q": "квадрат", "limit": 20})
            mats = j(r)
            check("admin materials search 200", r.status_code == 200, f"{r.status_code} {r.text[:300]}")

    # ------------------------------------------------------------------ billing
    r = c.get(API + "/billing/plans", headers=hs, params={"region": "RU"})
    plans = j(r)
    plan_items = plans.get("plans", []) if isinstance(plans, dict) else []
    codes = {p.get("code") for p in plan_items}
    check("billing plans: free/pro/family", r.status_code == 200 and {"free", "pro", "family"} <= codes, f"{r.status_code} {codes} {r.text[:200]}")
    pro_plan = next((p for p in plan_items if p.get("code") == "pro"), {})
    fam_plan = next((p for p in plan_items if p.get("code") == "family"), {})
    r = c.get(API + "/billing/subscription", headers=hs)
    sub0 = j(r)
    check("free subscription status", r.status_code == 200 and (sub0.get("effective_plan", {}).get("code") == "free" or sub0.get("effective_plan") == "free"), f"{r.status_code} {r.text[:300]}")
    r = c.post(API + "/billing/checkout", headers=hs, json={"plan_code": "pro", "period": "monthly"})
    co = j(r)
    check("mock checkout PRO returns subscription", r.status_code == 200 and bool(co.get("subscription")), f"{r.status_code} {r.text[:500]}")
    r = c.get(API + "/billing/subscription", headers=hs)
    sub1 = j(r)
    eff = sub1.get("effective_plan", {})
    eff_code = eff.get("code") if isinstance(eff, dict) else eff
    check("effective plan becomes pro", r.status_code == 200 and eff_code == "pro", f"{r.status_code} {r.text[:400]}")
    if r.status_code == 200:
        lim = (sub1.get("entitlements") or {}).get("limits", {})
        print("pro limits:", {k: lim.get(k) for k in ("ai_messages_per_day", "diagnostics_per_month", "catalog_attempts_per_day", "max_children", "history_days")})
        check("effective entitlements lifted (ai/day>15)", int(lim.get("ai_messages_per_day") or 0) > 15, str(lim)[:300])
        check("usage counters present", isinstance(sub1.get("usage"), dict) and bool(sub1.get("usage")), str(sub1.get("usage"))[:200])
    sub_id = (sub1.get("subscription") or {}).get("id") if isinstance(sub1.get("subscription"), dict) else None
    if sub_id:
        r = c.post(API + f"/billing/subscriptions/{sub_id}/cancel", headers=hs, json={"immediate": False})
        check("cancel at period end 200", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
        r = c.get(API + "/billing/subscription", headers=hs)
        s_now = j(r).get("subscription") or {}
        check("cancel sets cancel_at_period_end", s_now.get("cancel_at_period_end") is True, str(s_now)[:300])
        r = c.post(API + f"/billing/subscriptions/{sub_id}/resume", headers=hs)
        check("resume subscription 200", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
        r = c.get(API + "/billing/subscription", headers=hs)
        s_now = j(r).get("subscription") or {}
        check("resume clears cancel_at_period_end", s_now.get("cancel_at_period_end") is False, str(s_now)[:300])
    r = c.post(API + "/billing/restore", headers=hs, json={})
    check("restore 200", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
    # quota lifted after upgrade: diagnostics start must succeed again
    r = c.post(API + "/diagnostics/start", headers=hs, json={"exam_type": "oge", "subject_code": "math"})
    check("PRO: diagnostic start succeeds after upgrade", r.status_code == 201, f"{r.status_code} {r.text[:300]}")
    # parent → FAMILY for family report + multi-child capability
    r = c.post(API + "/billing/checkout", headers=hp, json={"plan_code": "family", "period": "monthly"})
    check("parent mock checkout FAMILY 200", r.status_code == 200 and bool(j(r).get("subscription")), f"{r.status_code} {r.text[:400]}")
    r = c.get(API + f"/family/children/{student_id}/report", headers=hp, params={"days": 30})
    rep2 = j(r)
    check("FAMILY report extended=true", r.status_code == 200 and rep2.get("extended") is True, f"{r.status_code} ext={rep2.get('extended')} {r.text[:300]}")
    if r.status_code == 200:
        check("FAMILY report includes dynamics/comparison", rep2.get("dynamics") is not None or rep2.get("comparison") is not None, str(rep2.keys()))

    # payments + refund with a fresh user (admin temporarily disables trial so a real mock payment is created)
    if ha:
        r = c.get(API + "/admin/plans", headers=ha)
        aplans = j(r)
        aplist = aplans if isinstance(aplans, list) else (aplans.get("items") or aplans.get("plans") or [])
        prior_trial = next((p.get("trial_days") for p in aplist if p.get("code") == "pro"), 7)
        r = c.patch(API + "/admin/plans/pro", headers=ha, json={"trial_days": 0})
        check("admin edits plan trial_days (no code change)", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
        r = c.post(API + "/billing/checkout", headers=hb, json={"plan_code": "pro", "period": "monthly"})
        co2 = j(r)
        sub_b = co2.get("subscription") or {}
        pay = co2.get("payment") or {}
        check("paid mock checkout creates active subscription + payment", r.status_code == 200 and sub_b.get("status") == "active" and bool(pay.get("id")), f"{r.status_code} {r.text[:500]}")
        r = c.get(API + "/billing/payments", headers=hb)
        pays = j(r)
        pays_list = pays if isinstance(pays, list) else pays.get("items", [])
        check("payments history contains succeeded payment", r.status_code == 200 and any(p.get("status") == "succeeded" for p in pays_list), f"{r.status_code} {r.text[:300]}")
        sub_b_id = sub_b.get("id")
        if sub_b_id:
            r = c.post(API + f"/admin/subscriptions/{sub_b_id}/refund", headers=ha, json={"reason": "E2E refund"})
            check("admin refund succeeds", r.status_code == 200, f"{r.status_code} {r.text[:400]}")
            r = c.get(API + "/billing/subscription", headers=hb)
            effb = j(r).get("effective_plan", {})
            check("after refund effective plan is free", r.status_code == 200 and (effb.get("code") if isinstance(effb, dict) else effb) == "free", f"{r.status_code} {r.text[:300]}")
        r = c.get(API + "/billing/payments", headers=hb)
        pays2 = j(r)
        pl2 = pays2 if isinstance(pays2, list) else pays2.get("items", [])
        check("payment marked refunded", any(p.get("status") == "refunded" for p in pl2), str(pl2)[:300])
        r = c.patch(API + "/admin/plans/pro", headers=ha, json={"trial_days": prior_trial})
        check("admin restores plan trial_days", r.status_code == 200, f"{r.status_code} {r.text[:300]}")
        r = c.post(API + "/admin/billing/reconcile", headers=ha)
        check("admin billing reconcile 200", r.status_code == 200, f"{r.status_code} {r.text[:300]}")

    # ---------------------------------------------------------------- notifications
    r = c.get(API + "/notifications", headers=hp)
    pn = j(r)
    types = [n.get("type") for n in pn.get("items", [])] if r.status_code == 200 else []
    check("parent receives learning notifications", r.status_code == 200 and ("diagnostic_completed" in types or "tutor_solved" in types), f"{r.status_code} {types} {r.text[:200]}")
    unread = pn.get("unread_count", 0) if r.status_code == 200 else 0
    if unread and r.status_code == 200:
        nid = pn["items"][0]["id"]
        r = c.post(API + f"/notifications/{nid}/read", headers=hp)
        check("mark notification read", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
        r = c.post(API + "/notifications/read-all", headers=hp)
        check("read-all notifications", r.status_code == 200, f"{r.status_code} {r.text[:200]}")

    # ------------------------------------------------------------ revoke & re-link
    r = c.delete(API + f"/family/links/{link_id}", headers=hs)
    check("student revokes parent link (204)", r.status_code == 204, f"{r.status_code} {r.text[:200]}")
    r = c.get(API + f"/family/children/{student_id}/overview", headers=hp)
    check("revoked parent loses access immediately (404)", r.status_code == 404, f"{r.status_code} {r.text[:200]}")
    r = c.get(API + "/family/children", headers=hp)
    check("parent children list empty after revoke", r.status_code == 200 and not (j(r).get("items") or []), r.text[:300])
    r = c.post(API + "/family/link-requests", headers=hp, json={"student_email": student_email, "share_history": True})
    check("parent can send new link request after revoke", r.status_code == 201, f"{r.status_code} {r.text[:300]}")

    # ---------------------------------------------------------------- summary
    print("\n" + "=" * 68)
    if failures:
        print(f"FAILED ({len(failures)}):")
        for f in failures:
            print(" -", f)
        print("RESULT: FAIL")
        return 1
    print("RESULT: ALL PASS (v2)")
    print("users:", student_email, parent_email, billing_email)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
