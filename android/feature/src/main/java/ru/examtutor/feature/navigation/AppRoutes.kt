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

    fun subjectSelect(examType: String): String = "subject_select?exam=$examType"
    fun goalSetup(examType: String, edit: Boolean = false): String = "goal_setup?exam=$examType&edit=$edit"
    fun task(taskId: String): String = "task/$taskId"
    fun tutor(sessionId: String): String = "tutor/$sessionId"
    fun diagnosticSession(sessionId: String): String = "diagnostic/$sessionId"
    fun diagnosticResult(sessionId: String): String = "diagnostic_result/$sessionId"
}

/** Bottom navigation tabs (labels always visible unless fontScale >= 1.5 → icon mode). */
enum class MainTab(val route: String, val label: String) {
    HOME(AppRoutes.HOME, "Главная"),
    PLAN(AppRoutes.PLAN, "План"),
    CATALOG(AppRoutes.CATALOG, "Каталог"),
    PROGRESS(AppRoutes.PROGRESS, "Прогресс"),
    PROFILE(AppRoutes.PROFILE, "Профиль"),
}

/** Targets Splash may resolve to; the app graph maps them to routes. */
enum class SplashTarget { ONBOARDING, AUTH, EXAM_SELECT, HOME }
