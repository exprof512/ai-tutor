"""Сквозной HTTP-сценарий ExamTutor: регистрация → диагностика → план → тьютор → прогресс → удаление.

Запуск (backend должен быть уже поднят, например scripts/start_backend_local.py):
    backend\\.venv\\Scripts\\python.exe scripts\\smoke_e2e.py
    set EXAMTUTOR_BASE_URL=http://127.0.0.1:8000 && ...

Скрипт использует реальный API и проверяет ответы. Эталоны берутся из проверенного
контента только для того, чтобы автоматически отвечать на задания диагностики; API
до отправки ответа эталоны не отдаёт. Никакие внешние сервисы не вызываются.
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
BASE = os.environ.get("EXAMTUTOR_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API = BASE + "/api/v1"


def task_id_for(slug: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://exam-tutor.local/tasks/{slug}"))


def main() -> int:
    tasks = json.loads((ROOT / "backend/content/tasks.json").read_text(encoding="utf-8"))
    by_id = {task_id_for(t["slug"]): t for t in tasks}
    email = f"lead_{int(time.time())}_{uuid.uuid4().hex[:6]}@example.com"
    password = "Password123!"
    c = httpx.Client(timeout=60.0)
    failures = []

    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))
        if not cond:
            failures.append(name)

    # --- health
    r = c.get(BASE + "/readyz")
    check("readyz 200", r.status_code == 200, r.text[:300])
    print("readyz:", r.json())

    # --- register
    r = c.post(API + "/auth/register", json={"email": email, "password": password, "display_name": "Анна"})
    check("register 201", r.status_code == 201, r.text[:500])
    if r.status_code != 201:
        return 1
    auth = r.json()
    access, refresh = auth["access_token"], auth["refresh_token"]
    h = {"Authorization": f"Bearer {access}"}
    user_id = auth["user"]["id"]
    print("user:", user_id)

    r = c.get(API + "/users/me", headers=h)
    check("me 200", r.status_code == 200 and r.json()["email"] == email, r.text[:300])

    # --- profile
    r = c.put(
        API + "/users/me/profile",
        headers=h,
        json={"exam_type": "oge", "subject_code": "math", "target_score": 24,
              "exam_date": "2027-06-09", "daily_minutes": 45},
    )
    check("profile 200", r.status_code == 200 and r.json()["onboarding_completed"], r.text[:500])
    print("profile:", r.text[:300])

    # --- catalog
    r = c.get(API + "/subjects", headers=h)
    check("subjects 200", r.status_code == 200 and len(r.json()["items"]) >= 1, r.text[:300])
    r = c.get(API + "/topics", headers=h, params={"exam_type": "oge", "subject_code": "math"})
    check("topics 200", r.status_code == 200 and len(r.json()["items"]) >= 1, r.text[:300])
    topics = r.json()["items"]
    r = c.get(API + "/tasks", headers=h, params={"exam_type": "oge", "subject_code": "math", "size": 50})
    check("tasks 200", r.status_code == 200 and r.json()["total"] >= 14, r.text[:300])
    task_items = r.json()["items"]
    print("tasks total:", len(task_items))
    r = c.get(API + "/tasks", headers=h, params={"exam_type": "oge", "difficulty": 2, "topic_id": topics[0]["id"]})
    check("tasks filter", r.status_code == 200, r.text[:300])
    print("filtered count:", r.json().get("total"))
    first = task_items[0]
    r = c.get(API + f"/tasks/{first['id']}", headers=h)
    check("task detail 200", r.status_code == 200, r.text[:300])
    detail = r.json()
    check("task detail no answer leak", "correct_answer" not in detail and "solution" not in detail, str(detail.keys()))
    print("detail keys:", sorted(detail.keys()))

    # --- diagnostics
    r = c.post(API + "/diagnostics/start", headers=h, json={"exam_type": "oge", "subject_code": "math"})
    check("diagnostics start 201", r.status_code == 201, r.text[:500])
    if r.status_code != 201:
        return 1
    state = r.json()
    diag_id = state["id"]
    print("diagnostic:", diag_id, state["status"], "current idx", state["current_question"]["index"])
    seen_idx = []
    for i in range(15):
        if state["status"] != "in_progress":
            break
        q = state["current_question"]
        seen_idx.append(q["index"])
        answer = by_id[q["task_id"]]["correct_answer"]
        if i == 3:
            answer = "999999"  # one deliberate mistake
        r = c.post(
            API + f"/diagnostics/{diag_id}/answer",
            headers=h,
            json={"task_id": q["task_id"], "answer": answer, "response_time_ms": 15000},
        )
        if r.status_code != 200:
            check(f"diagnostic answer {i+1}", False, r.text[:500])
            break
        ans = r.json()
        if ans["status"] == "completed":
            check("diagnostic completed", ans["result"] is not None, str(ans.keys()))
            result = ans["result"]
            state = {"status": "completed", "result": result, "id": diag_id}
            break
        state = {"id": diag_id, "status": "in_progress", "current_question": ans["next_question"]}
        # merge other fields for display only
    else:
        check("diagnostic loop finished", False, "too many iterations")
    print("diagnostic answers seen:", len(seen_idx), "indices:", seen_idx)
    r = c.get(API + f"/diagnostics/{diag_id}", headers=h)
    check("diagnostic GET", r.status_code == 200 and r.json()["status"] == "completed", r.text[:300])
    r = c.get(API + f"/diagnostics/{diag_id}/result", headers=h)
    check("diagnostic result 200", r.status_code == 200, r.text[:500])
    if r.status_code == 200:
        res = r.json()
        print("result:", {k: res[k] for k in ("correct_count", "answered_count", "readiness_percent", "readiness_level", "confidence")})
        print("summary:", res.get("summary", "")[:200])
        print("topics:", [(t["title"][:25], t["mastery"], t["status"]) for t in res["topics"]])
        print("plan_id:", res.get("plan_id"))
        check("diagnostic has plan", bool(res.get("plan_id")), str(res.keys()))
        check("diagnostic names strengths after a short test", len(res.get("strengths", [])) > 0, str(res.get("strengths")))

    # --- plan
    r = c.get(API + "/study-plan", headers=h)
    check("study-plan 200", r.status_code == 200, r.text[:500])
    plan = r.json() if r.status_code == 200 else {}
    if plan:
        print("plan items:", [(i["position"], i["title"][:40], i["status"], i["estimated_minutes"], i["recommended_task_id"]) for i in plan["items"]])
        check("plan has items", len(plan["items"]) > 0, "empty")
    r = c.post(API + "/study-plan/refresh", headers=h)
    check("plan refresh 200", r.status_code == 200, r.text[:300])

    # --- progress before attempts
    r = c.get(API + "/progress", headers=h, params={"days": 30})
    check("progress 200", r.status_code == 200, r.text[:500])
    progress = r.json()
    print("progress summary:", progress["summary"])
    print("readiness before:", {k: progress["exam_readiness"][k] for k in ("status", "percent", "confidence", "basis")})
    check("readiness gated before attempts", progress["exam_readiness"]["status"] == "insufficient_data" and progress["exam_readiness"]["percent"] is None, str(progress["exam_readiness"]))
    check("plan_progress present", "plan_progress" in progress and progress["plan_progress"] is not None, str(progress.keys()))

    # --- standalone attempt: wrong answer (also tests error feedback)
    task_wrong = task_items[0]
    r = c.post(API + f"/tasks/{task_wrong['id']}/attempts", headers=h,
               json={"answer": "0", "mode": "exam", "response_time_ms": 20000})
    check("attempt 200", r.status_code == 200, r.text[:500])
    att = r.json() if r.status_code == 200 else {}
    print("attempt keys:", sorted(att.keys()))
    if att:
        print("attempt correct?", att["is_correct"], "feedback:", att["feedback"], "error:", att["error_type"], "correct_answer hidden in task detail before, got now:", att["correct_answer"])
        check("attempt includes reference after submit", "correct_answer" in att and "solution" in att, str(att.keys()))
        check("standalone attempt not correct", att["is_correct"] is False, "unexpected correct for answer 0")
    # correct attempt
    task_right = task_items[1]
    right = by_id.get(task_right["id"])
    r = c.post(API + f"/tasks/{task_right['id']}/attempts", headers=h,
               json={"answer": right["correct_answer"], "mode": "practice", "response_time_ms": 25000})
    check("correct attempt 200", r.status_code == 200 and r.json()["is_correct"] is True, r.text[:500])
    if r.status_code == 200:
        print("correct attempt:", r.json()["feedback"], "plan_updated:", r.json().get("plan_updated"), "topic_mastery:", r.json().get("topic_mastery"))

    # --- tutor: learning, wrong -> hint -> explain -> rewind -> correct
    tutor_task = next(t for t in tasks if t["slug"] == "oge-numbers-01")
    r = c.post(API + "/tutor/sessions", headers=h, json={"task_id": task_id_for(tutor_task["slug"]), "mode": "learning"})
    check("tutor create 201", r.status_code == 201, r.text[:800])
    if r.status_code != 201:
        print("TUTOR CREATE FAILED:", r.text[:1500])
    else:
        sess = r.json()
        sid = sess["id"]
        print("tutor welcome:", sess["messages"][-1]["content"][:220])
        print("tutor state:", {k: sess[k] for k in ("status", "attempts", "hints_used", "help_level", "progress", "current_step", "can_rewind")})
        # wrong answer
        r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=h, json={"action": "message", "content": "2", "response_time_ms": 10000})
        check("tutor wrong 200", r.status_code == 200, r.text[:600])
        if r.status_code == 200:
            s = r.json()
            print("after wrong:", {k: s[k] for k in ("status", "attempts", "hints_used", "help_level", "progress", "can_rewind")})
            print("assistant:", s["messages"][-1]["content"][:300])
            print("eval:", s["messages"][-1].get("evaluation"))
            check("wrong attempt counted", s["attempts"] == 1, str(s["attempts"]))
        # hint
        r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=h, json={"action": "hint", "response_time_ms": 4000})
        check("tutor hint 200", r.status_code == 200, r.text[:500])
        if r.status_code == 200:
            s = r.json()
            print("after hint:", {k: s[k] for k in ("status", "attempts", "hints_used", "help_level", "progress")}, "|", s["messages"][-1]["content"][:180])
            check("hint counted", s["hints_used"] >= 1 and s["attempts"] == 1, str({k: s[k] for k in ("attempts", "hints_used")}))
        # explain
        r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=h, json={"action": "explain", "response_time_ms": 3000})
        check("tutor explain 200", r.status_code == 200, r.text[:500])
        if r.status_code == 200:
            s = r.json()
            print("after explain:", {k: s[k] for k in ("status", "attempts", "hints_used", "help_level", "progress")}, "|", s["messages"][-1]["content"][:200])
        # rewind
        r = c.post(API + f"/tutor/sessions/{sid}/rewind", headers=h)
        check("tutor rewind 200", r.status_code == 200, r.text[:500])
        if r.status_code == 200:
            s = r.json()
            print("after rewind:", {k: s[k] for k in ("status", "attempts", "hints_used", "help_level", "progress", "can_rewind")}, "msgs:", len(s["messages"]))
            check("rewind restored attempts", s["attempts"] == 1, str(s["attempts"]))
        # correct answer
        r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=h, json={"action": "message", "content": tutor_task["correct_answer"], "response_time_ms": 8000})
        check("tutor correct 200", r.status_code == 200, r.text[:700])
        if r.status_code == 200:
            s = r.json()
            print("after correct:", {k: s[k] for k in ("status", "attempts", "hints_used", "help_level", "progress", "can_rewind")}, "|", s["messages"][-1]["content"][:220])
            check("tutor solved", s["status"] == "solved" and s["progress"] == 100, str({k: s[k] for k in ("status", "progress")}))
            check("tutor success message is not duplicated", not s["messages"][-1]["content"].startswith("Верно! Верно!"), s["messages"][-1]["content"][:120])
        # list sessions
        r = c.get(API + "/tutor/sessions", headers=h)
        check("tutor list 200", r.status_code == 200 and len(r.json()["items"]) >= 1, r.text[:300])
        # foreign ownership test with second account
        email_b = f"lead_b_{int(time.time())}_{uuid.uuid4().hex[:6]}@example.com"
        rb = c.post(API + "/auth/register", json={"email": email_b, "password": password, "display_name": "Борис"})
        if rb.status_code == 201:
            hb = {"Authorization": "Bearer " + rb.json()["access_token"]}
            r = c.get(API + f"/tutor/sessions/{sid}", headers=hb)
            check("foreign tutor session not readable", r.status_code in (403, 404), f"{r.status_code} {r.text[:200]}")
            r = c.post(API + f"/tutor/sessions/{sid}/messages", headers=hb, json={"action": "hint"})
            check("foreign tutor write blocked", r.status_code in (403, 404), f"{r.status_code} {r.text[:200]}")
            r = c.get(API + f"/diagnostics/{diag_id}/result", headers=hb)
            check("foreign diagnostic blocked", r.status_code in (403, 404), f"{r.status_code} {r.text[:200]}")
            r = c.delete(API + "/users/me", headers=hb)
            check("delete second user 204", r.status_code == 204, r.text[:200])

    # --- RAG search (may be empty if not ingested)
    r = c.get(API + "/rag/search", headers=h, params={"q": "сколько времени отводится на ОГЭ по математике", "exam_type": "oge", "limit": 3})
    print("rag search:", r.status_code, r.text[:500])
    check("rag search 200", r.status_code == 200, r.text[:300])
    if r.status_code == 200:
        rag_items = r.json().get("items", [])
        check("rag search finds official FIPI context", len(rag_items) > 0, "RAG не проиндексирован? запустите scripts/ingest_fipi.py --recreate")
        check("rag URLs are official https", all(str(i.get("source_url", "")).startswith("https://doc.fipi.ru/") for i in rag_items), str(rag_items[:1])[:200])

    # --- refresh rotation
    r = c.post(API + "/auth/refresh", json={"refresh_token": refresh})
    check("refresh 200", r.status_code == 200, r.text[:300])
    if r.status_code == 200:
        new_refresh = r.json()["refresh_token"]
        r = c.post(API + "/auth/refresh", json={"refresh_token": refresh})
        check("old refresh revoked", r.status_code == 401, f"{r.status_code} {r.text[:200]}")
        r = c.post(API + "/auth/refresh", json={"refresh_token": new_refresh})
        check("new refresh works", r.status_code == 200, r.text[:200])
        if r.status_code == 200:
            access = r.json()["access_token"]
            refresh = r.json()["refresh_token"]
            h = {"Authorization": f"Bearer {access}"}

    # --- progress after attempts
    r = c.get(API + "/progress", headers=h, params={"days": 30})
    check("progress after 200", r.status_code == 200, r.text[:400])
    if r.status_code == 200:
        p = r.json()
        print("summary after:", p["summary"])
        print("readiness after:", {k: p["exam_readiness"][k] for k in ("status", "percent", "confidence", "basis")})
        print("topics after:", [(t["title"][:25], t["mastery"], t["status"], t["attempts"]) for t in p["topics"]])
        check("progress attempts counted", p["summary"]["attempts_count"] >= 3, str(p["summary"]))
        check("readiness still gated (<10 attempts)", p["exam_readiness"]["status"] == "insufficient_data", str(p["exam_readiness"]))
        check("plan updated after attempts", p.get("plan_progress", {}).get("total_items", 0) > 0, str(p.get("plan_progress")))

    # --- доводим число активных попыток до порога готовности (10) и проверяем, что она появляется
    for task_item in task_items:
        if p["summary"]["attempts_count"] >= 10:
            break
        answer = by_id.get(task_item["id"], {}).get("correct_answer")
        if answer is None:
            continue
        rr = c.post(API + f"/tasks/{task_item['id']}/attempts", headers=h,
                    json={"answer": answer, "mode": "practice", "response_time_ms": 12000})
        if rr.status_code == 200:
            p = c.get(API + "/progress", headers=h, params={"days": 30}).json()
    check("10+ active attempts accumulated", p["summary"]["attempts_count"] >= 10, str(p["summary"]))
    ready = p["exam_readiness"]
    print("readiness after 10 attempts:", {k: ready.get(k) for k in ("status", "percent", "level", "confidence", "basis")})
    check("readiness available after threshold", ready.get("status") == "available" and isinstance(ready.get("percent"), int), str(ready))
    check("readiness basis is explained", bool(ready.get("basis")) and "попыток" in ready["basis"], str(ready.get("basis")))
    check("no fake exam score forecast", "predicted_exam_score" not in ready, "readiness must not claim an exam score")

    # --- logout and delete account
    r = c.post(API + "/auth/logout", headers=h, json={"refresh_token": refresh})
    check("logout 204", r.status_code == 204, r.text[:200])
    r = c.post(API + "/auth/refresh", json={"refresh_token": refresh})
    check("refresh after logout 401", r.status_code == 401, f"{r.status_code} {r.text[:200]}")
    r = c.delete(API + "/users/me", headers=h)
    check("delete account 204", r.status_code == 204, r.text[:300])
    r = c.post(API + "/auth/login", json={"email": email, "password": password})
    check("login after delete 401", r.status_code == 401, f"{r.status_code} {r.text[:200]}")

    print("\nRESULT:", "ALL PASS" if not failures else f"{len(failures)} FAILURES: {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
