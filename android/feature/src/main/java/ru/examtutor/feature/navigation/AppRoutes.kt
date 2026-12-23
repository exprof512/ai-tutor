package ru.examtutor.feature.navigation

import ru.examtutor.core.design.ExamTheme

/** Navigation destinations. The graph itself lives in :app; feature screens only use constants. */
object AppRoutes {
    const val SPLASH = "splash"
    const val ONBOARDING = "onboarding"
    const val AUTH = "auth"

    const val EXAM_SELECT = "exam_select"
    const val SUBJECT_SELECT = "subject_select?exam={exam}"
    const val GOAL_SETUP = "goal_setup?exam={exam}&edit={edit}"

    const val HOME = "home"
    const val PLAN = "plan"
    const val CATALOG = "catalog"
    const val PROGRESS = "progress"
    const val PROFILE = "profile"

    const val DIAGNOSTIC_INTRO = "diagnostic_intro"
    const val DIAGNOSTIC_SESSION = "diagnostic/{sessionId}"
    const val DIAGNOSTIC_RESULT = "diagnostic_result/{sessionId}"

    const val TASK = "task/{taskId}"
    const val TUTOR = "tutor/{sessionId}"

    // Extension v2: student screens.
    const val HISTORY = "history"
    const val HISTORY_DETAIL = "history/{type}/{id}"
    const val MISTAKES = "mistakes"
    const val SUPPORT = "support"
    const val SUPPORT_NEW = "support/new?category={category}&subject={subject}&task_id={taskId}&session_id={sessionId}"
    const val SUPPORT_TICKET = "support/ticket/{ticketId}"
    const val BILLING = "billing"

    // Extension v2: parent cabinet.
    const val PARENT_HOME = "parent_home"
    const val PARENT_BILLING = "parent_billing"
    const val PARENT_SUPPORT = "parent_support"
    const val PARENT_PROFILE = "parent_profile"
    const val PARENT_CHILD = "parent/child/{studentId}?tab={tab}"
    const val PARENT_HISTORY_DETAIL = "parent/child/{studentId}/history/{type}/{id}"

    fun subjectSelect(examType: String): String = "subject_select?exam=$examType"
    fun goalSetup(examType: String, edit: Boolean = false): String = "goal_setup?exam=$examType&edit=$edit"
    fun task(taskId: String): String = "task/$taskId"
    fun tutor(sessionId: String): String = "tutor/$sessionId"
    fun diagnosticSession(sessionId: String): String = "diagnostic/$sessionId"
    fun diagnosticResult(sessionId: String): String = "diagnostic_result/$sessionId"
    fun historyDetail(type: String, id: String): String = "history/$type/$id"
    fun supportTicket(ticketId: String): String = "support/ticket/$ticketId"
    fun parentChild(studentId: String, tab: String = "overview"): String = "parent/child/$studentId?tab=$tab"
    fun parentHistoryDetail(studentId: String, type: String, id: String): String =
        "parent/child/$studentId/history/$type/$id"
    fun supportNew(
        category: String = "other",
        subject: String = "",
        taskId: String = "",
        sessionId: String = "",
    ): String {
        fun enc(value: String): String = java.net.URLEncoder.encode(value, "UTF-8")
        return "support/new?category=${enc(category)}&subject=${enc(subject)}&task_id=${enc(taskId)}&session_id=${enc(sessionId)}"
    }
}

/** Bottom navigation tabs (labels always visible unless fontScale >= 1.5 → icon mode). */
enum class MainTab(val route: String, val label: String) {
    HOME(AppRoutes.HOME, "Главная"),
    PLAN(AppRoutes.PLAN, "План"),
    CATALOG(AppRoutes.CATALOG, "Каталог"),
    PROGRESS(AppRoutes.PROGRESS, "Прогресс"),
    PROFILE(AppRoutes.PROFILE, "Профиль"),
}

/** Bottom navigation tabs of the parent cabinet. */
enum class ParentTab(val route: String, val label: String) {
    CHILDREN(AppRoutes.PARENT_HOME, "Дети"),
    SUBSCRIPTION(AppRoutes.PARENT_BILLING, "Подписка"),
    SUPPORT(AppRoutes.PARENT_SUPPORT, "Поддержка"),
    PROFILE(AppRoutes.PARENT_PROFILE, "Профиль"),
}

/** Targets Splash may resolve to; the app graph maps them to routes. */
enum class SplashTarget { ONBOARDING, AUTH, EXAM_SELECT, HOME, PARENT_HOME }
