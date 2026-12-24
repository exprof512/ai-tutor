package ru.examtutor.domain.repository

import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.AttemptResult
import ru.examtutor.domain.model.AuthResult
import ru.examtutor.domain.model.DiagnosticAnswerResponse
import ru.examtutor.domain.model.DiagnosticResult
import ru.examtutor.domain.model.DiagnosticState
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.Profile
import ru.examtutor.domain.model.ProfileUpdate
import ru.examtutor.domain.model.ProgressSnapshot
import ru.examtutor.domain.model.StudyPlan
import ru.examtutor.domain.model.Subject
import ru.examtutor.domain.model.Task
import ru.examtutor.domain.model.TaskFilter
import ru.examtutor.domain.model.TaskMode
import ru.examtutor.domain.model.TaskPage
import ru.examtutor.domain.model.ThemeMode
import ru.examtutor.domain.model.Topic
import ru.examtutor.domain.model.TutorAction
import ru.examtutor.domain.model.TutorMode
import ru.examtutor.domain.model.TutorSession
import ru.examtutor.domain.model.TutorSessionSummary
import ru.examtutor.domain.model.User

interface AuthRepository {
    suspend fun register(
        email: String,
        password: String,
        displayName: String,
        role: String = "student",
    ): AppResult<AuthResult>
    suspend fun login(email: String, password: String): AppResult<AuthResult>
    suspend fun me(): AppResult<User>

    /** Best-effort server logout; local tokens are cleared even if the network call fails. */
    suspend fun logout()
}

interface ProfileRepository {
    suspend fun updateProfile(input: ProfileUpdate): AppResult<Profile>
    suspend fun updateDisplayName(displayName: String): AppResult<User>
    suspend fun deleteAccount(): AppResult<Unit>
}

interface CatalogRepository {
    suspend fun subjects(): AppResult<List<Subject>>
    suspend fun topics(examType: ExamType, subjectCode: String = "math"): AppResult<List<Topic>>
    suspend fun tasks(filter: TaskFilter): AppResult<TaskPage>
    suspend fun task(taskId: String): AppResult<Task>
    suspend fun submitAttempt(
        taskId: String,
        answer: String,
        reasoning: String? = null,
        mode: TaskMode,
        responseTimeMs: Long? = null,
    ): AppResult<AttemptResult>
}

interface DiagnosticRepository {
    suspend fun start(examType: ExamType, subjectCode: String = "math"): AppResult<DiagnosticState>
    suspend fun get(sessionId: String): AppResult<DiagnosticState>
    suspend fun answer(
        sessionId: String,
        taskId: String,
        answer: String,
        responseTimeMs: Long? = null,
    ): AppResult<DiagnosticAnswerResponse>

    suspend fun result(sessionId: String): AppResult<DiagnosticResult>

    /** Locally persisted id of the in-progress diagnostic (API has no "get active" endpoint). */
    suspend fun activeSessionId(): String?
    suspend fun setActiveSessionId(sessionId: String?)
}

interface PlanRepository {
    /** Returns `Success(null)` when the server responds 404 plan_not_found (no plan yet). */
    suspend fun getPlan(): AppResult<StudyPlan?>

    /** Returns `Success(null)` when the server responds 404 plan_not_found. */
    suspend fun refresh(): AppResult<StudyPlan?>
}

interface TutorRepository {
    suspend fun createSession(taskId: String, mode: TutorMode): AppResult<TutorSession>
    suspend fun getSession(sessionId: String): AppResult<TutorSession>
    suspend fun sendAction(
        sessionId: String,
        action: TutorAction,
        content: String? = null,
        responseTimeMs: Long? = null,
    ): AppResult<TutorSession>

    suspend fun rewind(sessionId: String): AppResult<TutorSession>
    suspend fun sessions(taskId: String? = null, limit: Int = 10): AppResult<List<TutorSessionSummary>>
}

interface ProgressRepository {
    suspend fun progress(days: Int = 30): AppResult<ProgressSnapshot>
}

/**
 * Non-sensitive, device-local preferences needed by feature ViewModels:
 * theme choice, onboarding flag, in-progress diagnostic session id.
 * Backed by DataStore in :data; JWTs are never exposed through this interface.
 */
interface UserPreferencesRepository {
    suspend fun themeMode(): ThemeMode
    suspend fun setThemeMode(mode: ThemeMode)
    suspend fun userRole(): String
    suspend fun setUserRole(role: String)
    suspend fun isOnboardingSeen(): Boolean
    suspend fun setOnboardingSeen(seen: Boolean)
    suspend fun activeDiagnosticId(): String?
    suspend fun setActiveDiagnosticId(sessionId: String?)
    suspend fun clearSessionScopedData()
    suspend fun clearAll()
}
