package ru.examtutor.domain.model

import java.time.LocalDate

// ---------------------------------------------------------------------------
// Enums (API values from docs/API.md + Russian UI labels; the app is RU-only)
// ---------------------------------------------------------------------------

enum class ExamType(val apiValue: String, val label: String) {
    OGE("oge", "ОГЭ"),
    EGE("ege", "ЕГЭ");

    val fullLabel: String get() = if (this == OGE) "ОГЭ · Математика" else "ЕГЭ · Математика (профиль)"

    companion object {
        fun fromApi(value: String?): ExamType? = entries.firstOrNull { it.apiValue == value }
    }
}

enum class TaskType(val apiValue: String, val label: String) {
    SINGLE_CHOICE("single_choice", "С выбором ответа"),
    SHORT_ANSWER("short_answer", "Краткий ответ"),
    OPEN_RESPONSE("open_response", "Развёрнутый ответ"),
    UNKNOWN("unknown", "Задание");

    companion object {
        fun fromApi(value: String?): TaskType = entries.firstOrNull { it.apiValue == value } ?: UNKNOWN
    }
}

enum class AnswerFormat(val apiValue: String) {
    INTEGER("integer"),
    DECIMAL("decimal"),
    TEXT("text"),
    CHOICE("choice"),
    UNKNOWN("unknown");

    val isNumeric: Boolean get() = this == INTEGER || this == DECIMAL

    companion object {
        fun fromApi(value: String?): AnswerFormat = entries.firstOrNull { it.apiValue == value } ?: UNKNOWN
    }
}

enum class TaskMode(val apiValue: String, val label: String) {
    LEARNING("learning", "Обучение"),
    PRACTICE("practice", "Практика"),
    EXAM("exam", "Экзамен");

    companion object {
        fun fromApi(value: String?): TaskMode = entries.firstOrNull { it.apiValue == value } ?: LEARNING
    }
}

enum class TutorMode(val apiValue: String, val label: String, val description: String) {
    LEARNING(
        "learning",
        "Обучение",
        "Подсказки шаг за шагом, разбор после ошибок. Спокойный темп и максимум поддержки.",
    ),
    PRACTICE(
        "practice",
        "Практика",
        "Короткие ответы, не больше одной подсказки и одного объяснения. Как на пробнике.",
    ),
    EXAM("exam", "Экзамен", "Без тьютора: только ответ и проверка после отправки.");

    companion object {
        fun fromApi(value: String?): TutorMode = entries.firstOrNull { it.apiValue == value } ?: LEARNING
    }
}

enum class TutorAction(val apiValue: String) {
    MESSAGE("message"),
    HINT("hint"),
    EXPLAIN("explain"),
    SOLVE("solve"),
}

enum class MessageRole { USER, ASSISTANT, UNKNOWN }

enum class MessageKind {
    TEXT, HINT, EXPLANATION, SOLUTION, WELCOME, UNKNOWN;

    companion object {
        fun fromApi(value: String?): MessageKind = when (value) {
            "text" -> TEXT
            "hint" -> HINT
            "explanation" -> EXPLANATION
            "solution" -> SOLUTION
            "welcome" -> WELCOME
            else -> UNKNOWN
        }
    }
}

enum class TutorStatus(val apiValue: String) {
    ACTIVE("active"),
    SOLVED("solved"),
    SOLUTION_SHOWN("solution_shown"),
    UNKNOWN("unknown");

    companion object {
        fun fromApi(value: String?): TutorStatus = entries.firstOrNull { it.apiValue == value } ?: UNKNOWN
    }
}

enum class MasteryStatus(val apiValue: String) {
    STRONG("strong"),
    DEVELOPING("developing"),
    WEAK("weak"),
    NOT_ASSESSED("not_assessed"),
    UNKNOWN("unknown");

    val label: String
        get() = when (this) {
            STRONG -> "Сильная тема"
            DEVELOPING -> "В процессе"
            WEAK -> "Зона роста"
            NOT_ASSESSED -> "Нет данных"
            UNKNOWN -> "Нет данных"
        }

    companion object {
        fun fromApi(value: String?): MasteryStatus = entries.firstOrNull { it.apiValue == value } ?: UNKNOWN
    }
}

enum class PlanItemStatus(val apiValue: String) {
    NOT_STARTED("not_started"),
    IN_PROGRESS("in_progress"),
    COMPLETED("completed"),
    UNKNOWN("unknown");

    val label: String
        get() = when (this) {
            NOT_STARTED -> "Не начато"
            IN_PROGRESS -> "В работе"
            COMPLETED -> "Готово"
            UNKNOWN -> "В плане"
        }

    companion object {
        fun fromApi(value: String?): PlanItemStatus = entries.firstOrNull { it.apiValue == value } ?: UNKNOWN
    }
}

enum class PlanStatus(val apiValue: String) {
    ACTIVE("active"),
    ARCHIVED("archived"),
    UNKNOWN("unknown");

    companion object {
        fun fromApi(value: String?): PlanStatus = entries.firstOrNull { it.apiValue == value } ?: UNKNOWN
    }
}

enum class DiagnosticStatus(val apiValue: String) {
    IN_PROGRESS("in_progress"),
    COMPLETED("completed"),
    ABANDONED("abandoned"),
    UNKNOWN("unknown");

    companion object {
        fun fromApi(value: String?): DiagnosticStatus = entries.firstOrNull { it.apiValue == value } ?: UNKNOWN
    }
}

enum class ReadinessStatus(val apiValue: String) {
    AVAILABLE("available"),
    INSUFFICIENT_DATA("insufficient_data"),
    UNKNOWN("unknown");

    companion object {
        fun fromApi(value: String?): ReadinessStatus = entries.firstOrNull { it.apiValue == value } ?: UNKNOWN
    }
}

enum class ThemeMode {
    SYSTEM, LIGHT, DARK;

    companion object {
        fun fromStorage(value: String?): ThemeMode? = entries.firstOrNull { it.name == value }
    }
}

// ---------------------------------------------------------------------------
// Auth / profile
// ---------------------------------------------------------------------------

data class AuthTokens(
    val accessToken: String,
    val refreshToken: String,
    val expiresIn: Long = 0,
)

data class AuthResult(
    val tokens: AuthTokens,
    val user: User,
)

data class User(
    val id: String,
    val email: String,
    val displayName: String,
    val role: String = "student",
    val createdAt: String? = null,
    val profile: Profile? = null,
) {
    val isParent: Boolean get() = role == "parent"
    val isStudent: Boolean get() = role != "parent"
}

data class Profile(
    val examType: ExamType,
    val subjectCode: String = "math",
    val targetScore: Int,
    val examDate: LocalDate? = null,
    val dailyMinutes: Int = 45,
    val onboardingCompleted: Boolean = true,
    val diagnosticCompleted: Boolean = false,
    val updatedAt: String? = null,
)

data class ProfileUpdate(
    val examType: ExamType,
    val subjectCode: String = "math",
    val targetScore: Int,
    val examDate: LocalDate?,
    val dailyMinutes: Int,
)

// ---------------------------------------------------------------------------
// Catalog
// ---------------------------------------------------------------------------

data class ExamInfo(
    val id: Int,
    val code: String,
    val examType: ExamType,
    val title: String,
    val maxPrimaryScore: Int,
    val durationMinutes: Int,
)

data class Subject(
    val id: Int,
    val code: String,
    val name: String,
    val description: String,
    val exams: List<ExamInfo>,
)

data class Topic(
    val id: Int,
    val code: String,
    val title: String,
    val description: String,
    val examType: ExamType?,
    val subjectCode: String = "math",
    val orderIndex: Int = 0,
    val taskCount: Int = 0,
)

data class TopicRef(val id: Int, val title: String)

data class Choice(val key: String, val text: String)

data class TaskSource(
    val kind: String,
    val label: String,
    val url: String? = null,
    val publicationYear: Int? = null,
)

data class CriteriaLevel(val score: Double?, val text: String)

data class Criteria(val maxScore: Double?, val levels: List<CriteriaLevel>)

data class Task(
    val id: String,
    val examType: ExamType,
    val subjectCode: String = "math",
    val topic: TopicRef,
    val examNumber: Int,
    val difficulty: Int,
    val taskType: TaskType,
    val answerFormat: AnswerFormat,
    val statement: String,
    val choices: List<Choice>? = null,
    val unit: String? = null,
    val hasFormula: Boolean = false,
    val isVerified: Boolean = true,
    val source: TaskSource,
    val hintCount: Int? = null,
    val criteria: Criteria? = null,
)

data class TaskFilter(
    val examType: ExamType? = null,
    val subjectCode: String? = "math",
    val topicId: Int? = null,
    val difficulty: Int? = null,
    val examNumber: Int? = null,
    val taskType: TaskType? = null,
    val search: String? = null,
    val page: Int = 1,
    val size: Int = 20,
)

data class TaskPage(
    val items: List<Task>,
    val total: Int,
    val page: Int,
    val size: Int,
    val pages: Int,
) {
    val hasMore: Boolean get() = page < pages
}

data class TopicMastery(
    val topicId: Int,
    val title: String = "",
    val mastery: Double,
    val confidence: Double = 0.0,
    val attempts: Int = 0,
    val correct: Int = 0,
    val status: MasteryStatus = MasteryStatus.UNKNOWN,
)

data class AttemptProgress(
    val tasksSolved: Int,
    val attemptsCount: Int,
    val accuracyPercent: Double,
)

data class AttemptResult(
    val attemptId: String,
    val taskId: String,
    val isCorrect: Boolean,
    val score: Double,
    val feedback: String,
    val errorType: String? = null,
    val correctAnswer: String = "",
    val solution: String = "",
    val criteria: Criteria? = null,
    val topicMastery: TopicMastery? = null,
    val planUpdated: Boolean = false,
    val progress: AttemptProgress? = null,
    val verification: Verification? = null,
)

// ---------------------------------------------------------------------------
// Diagnostics
// ---------------------------------------------------------------------------

data class DiagnosticQuestion(
    val index: Int,
    val total: Int,
    val taskId: String,
    val topic: TopicRef,
    val examNumber: Int,
    val difficulty: Int,
    val taskType: TaskType,
    val answerFormat: AnswerFormat,
    val statement: String,
    val choices: List<Choice>? = null,
    val unit: String? = null,
    val skill: DiagnosticSkill? = null,
    val selectionReason: String? = null,
)

data class DiagnosticGap(
    val topicId: Int,
    val title: String,
    val mastery: Double,
    val errorTypes: List<String> = emptyList(),
    val recommendation: String = "",
)

data class DiagnosticResult(
    val sessionId: String,
    val examType: ExamType?,
    val subjectCode: String = "math",
    val completedAt: String? = null,
    val answeredCount: Int = 0,
    val correctCount: Int = 0,
    val abilityEstimate: Double = 0.0,
    val readinessPercent: Int = 0,
    val readinessLevel: String? = null,
    val confidence: String? = null,
    val summary: String = "",
    val basis: String = "",
    val topics: List<TopicMastery> = emptyList(),
    val strengths: List<TopicMastery> = emptyList(),
    val weaknesses: List<TopicMastery> = emptyList(),
    val gaps: List<DiagnosticGap> = emptyList(),
    val planId: String? = null,
    val overallLevel: String? = null,
    val criticalGaps: List<CriticalGap> = emptyList(),
    val skills: List<DiagnosticSkillMastery> = emptyList(),
    val recommendedTopicOrder: List<RecommendedTopic> = emptyList(),
    val recommendedSessionsPerWeek: Int? = null,
    val stopReason: String? = null,
    val confidenceLabel: String? = null,
    val confidenceScore: Double? = null,
)

data class DiagnosticState(
    val id: String,
    val status: DiagnosticStatus,
    val examType: ExamType?,
    val subjectCode: String = "math",
    val totalQuestions: Int = 10,
    val answeredCount: Int = 0,
    val timeLimitSeconds: Int = 900,
    val remainingSeconds: Int = 900,
    val progressPercent: Int = 0,
    val currentQuestion: DiagnosticQuestion? = null,
    val result: DiagnosticResult? = null,
)

data class DiagnosticAnswerResponse(
    val accepted: Boolean,
    val answeredCount: Int,
    val totalQuestions: Int,
    val progressPercent: Int,
    val status: DiagnosticStatus,
    val nextQuestion: DiagnosticQuestion? = null,
    val result: DiagnosticResult? = null,
)

// ---------------------------------------------------------------------------
// Study plan
// ---------------------------------------------------------------------------

data class PlanItem(
    val id: String,
    val position: Int,
    val topic: TopicRef,
    val title: String,
    val description: String,
    val priority: Int,
    val estimatedMinutes: Int,
    val status: PlanItemStatus,
    val masteryAtPlan: Double? = null,
    val recommendedTaskId: String? = null,
    val completedAt: String? = null,
)

data class StudyPlan(
    val id: String,
    val examType: ExamType,
    val subjectCode: String = "math",
    val targetScore: Int,
    val examDate: LocalDate? = null,
    val dailyMinutes: Int = 45,
    val status: PlanStatus = PlanStatus.ACTIVE,
    val version: Int = 1,
    val generatedAt: String? = null,
    val updatedAt: String? = null,
    val rationale: String = "",
    val progressPercent: Int = 0,
    val completedItems: Int = 0,
    val totalItems: Int = 0,
    val items: List<PlanItem> = emptyList(),
) {
    val nextItem: PlanItem? get() = items.filter { it.status != PlanItemStatus.COMPLETED }.minByOrNull { it.priority }
}

// ---------------------------------------------------------------------------
// AI tutor
// ---------------------------------------------------------------------------

data class TutorSource(
    val title: String,
    val url: String? = null,
    val excerpt: String = "",
    val documentTitle: String? = null,
)

data class TutorEvaluation(
    val isCorrect: Boolean? = null,
    val errorType: String? = null,
    val feedback: String? = null,
    val score: Double? = null,
)

data class TutorMessage(
    val id: String,
    val role: MessageRole,
    val kind: MessageKind,
    val content: String,
    val hint: String? = null,
    val explanation: String? = null,
    val nextQuestion: String? = null,
    val status: TutorStatus? = null,
    val progress: Int? = null,
    val sources: List<TutorSource> = emptyList(),
    val evaluation: TutorEvaluation? = null,
    val createdAt: String? = null,
    val verification: Verification? = null,
    val provider: String? = null,
    val model: String? = null,
    val promptVersion: String? = null,
    val responseTimeMs: Int? = null,
) {
    val isUser: Boolean get() = role == MessageRole.USER
}

data class TutorSession(
    val id: String,
    val mode: TutorMode,
    val status: TutorStatus,
    val task: Task?,
    val attempts: Int = 0,
    val hintsUsed: Int = 0,
    val helpLevel: Int = 0,
    val progress: Int = 0,
    val currentStep: Int = 1,
    val attemptsLimit: Int = 3,
    val helpLimit: Int = 3,
    val canHint: Boolean = true,
    val canExplain: Boolean = true,
    val canSolve: Boolean = true,
    val canRewind: Boolean = false,
    val messages: List<TutorMessage> = emptyList(),
    val createdAt: String? = null,
    val updatedAt: String? = null,
)

data class TutorSessionSummary(
    val id: String,
    val taskId: String,
    val taskStatementPreview: String,
    val topicTitle: String,
    val mode: TutorMode,
    val status: TutorStatus,
    val progress: Int,
    val attempts: Int,
    val createdAt: String? = null,
    val updatedAt: String? = null,
)

// ---------------------------------------------------------------------------
// Progress
// ---------------------------------------------------------------------------

data class ProgressSummary(
    val tasksSolved: Int = 0,
    val attemptsCount: Int = 0,
    val correctAttempts: Int = 0,
    val accuracyPercent: Double = 0.0,
    val studyMinutes: Int = 0,
    val streakDays: Int = 0,
    val topicsAssessed: Int = 0,
    val topicsTotal: Int = 0,
)

data class ExamReadiness(
    val status: ReadinessStatus = ReadinessStatus.UNKNOWN,
    val percent: Int? = null,
    val level: String? = null,
    val confidence: String? = null,
    val dataPoints: Int = 0,
    val minDataPoints: Int = 10,
    val topicsCovered: Int = 0,
    val minTopics: Int = 3,
    val diagnosticCompleted: Boolean = false,
    val basis: String = "",
    val disclaimer: String = "",
)

data class TopicProgress(
    val topicId: Int,
    val title: String,
    val masteryPercent: Int,
    val mastery: Double = 0.0,
    val confidence: Double = 0.0,
    val attempts: Int = 0,
    val correct: Int = 0,
    val status: MasteryStatus = MasteryStatus.UNKNOWN,
)

data class DynamicsPoint(
    val date: LocalDate,
    val attempts: Int = 0,
    val correct: Int = 0,
    val accuracyPercent: Double = 0.0,
)

data class RecentAttempt(
    val id: String,
    val taskId: String,
    val taskStatementPreview: String,
    val topicTitle: String,
    val isCorrect: Boolean,
    val mode: TaskMode = TaskMode.PRACTICE,
    val createdAt: String? = null,
)

data class PlanProgress(
    val completedItems: Int = 0,
    val totalItems: Int = 0,
    val percent: Int = 0,
)

data class ProgressSnapshot(
    val generatedAt: String? = null,
    val summary: ProgressSummary = ProgressSummary(),
    val examReadiness: ExamReadiness = ExamReadiness(),
    val topics: List<TopicProgress> = emptyList(),
    val weakTopics: List<TopicProgress> = emptyList(),
    val dynamics: List<DynamicsPoint> = emptyList(),
    val recentAttempts: List<RecentAttempt> = emptyList(),
    val planProgress: PlanProgress = PlanProgress(),
    val skills: List<DiagnosticSkillMastery> = emptyList(),
)
