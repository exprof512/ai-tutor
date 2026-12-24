package ru.examtutor.domain.model

import java.time.LocalDate

// ---------------------------------------------------------------------------
// Verification Engine (v2 contract, backward compatible: all fields optional)
// ---------------------------------------------------------------------------

data class VerificationDimension(
    val title: String,
    val label: String,
    val note: String? = null,
)

data class Verification(
    val isCorrect: Boolean? = null,
    val confidence: Double? = null,
    val method: String = "",
    val level: Int? = null,
    val referenceAnswer: String? = null,
    val explanation: String = "",
    val sources: List<String> = emptyList(),
    val warnings: List<String> = emptyList(),
    val statusLabel: String = "",
    val requiresManualReview: Boolean = false,
    val dimensions: List<VerificationDimension> = emptyList(),
) {
    val methodLabel: String get() = VerificationText.methodLabel(method)
    val headline: String get() = statusLabel.ifBlank { methodLabel }

    /** Confidence is a 0..1 float in the contract; tolerate 0..100 defensively. */
    val confidencePercent: Int?
        get() = confidence?.let {
            val pct = if (it <= 1.0) it * 100.0 else it
            pct.coerceIn(0.0, 100.0).let { v -> Math.round(v).toInt() }
        }

    val hasData: Boolean
        get() = statusLabel.isNotBlank() || method.isNotBlank() || confidence != null || level != null
}

object VerificationText {
    fun methodLabel(method: String): String = when (method) {
        "official_reference" -> "Проверено по официальному эталону"
        "reference_answer" -> "Проверено по эталонному ответу"
        "programmatic" -> "Проверено программно"
        "rule_based", "rag_source" -> "Подтверждено учебным источником"
        "ai_review" -> "Оценено AI"
        "manual_review" -> "Проверено экспертом"
        "unverified" -> "Требует дополнительной проверки"
        else -> "Проверка ответа"
    }

    fun confidenceText(value: Double?): String? {
        if (value == null) return null
        val pct = if (value <= 1.0) value * 100.0 else value
        return "${pct.coerceIn(0.0, 100.0).let { Math.round(it).toInt() }}%"
    }

    /** Honest caveat shown under the badge: AI confidence is not a guarantee of truth. */
    fun disclaimer(v: Verification): String = when (v.method) {
        "ai_review" -> "Оценка сделана AI и не гарантирует безошибочность. Проверь разбор и при сомнении сообщи об ошибке."
        "unverified" -> "Автоматическая проверка не дала уверенного результата. Ответ стоит перепроверить."
        else -> if (v.requiresManualReview) {
            "Автоматические проверки разошлись — ответ отправлен на ручную проверку."
        } else {
            "Это оценка по текущим правилам и эталонам, а не гарантия балла на экзамене."
        }
    }
}

// ---------------------------------------------------------------------------
// Diagnostic v2 additions
// ---------------------------------------------------------------------------

data class DiagnosticSkill(
    val id: Int = 0,
    val code: String = "",
    val title: String = "",
)

data class CriticalGap(
    val skillId: Int = 0,
    val skillCode: String = "",
    val title: String = "",
    val topicId: Int? = null,
    val topicTitle: String = "",
    val mastery: Double = 0.0,
    val confidence: Double = 0.0,
    val recommendation: String = "",
)

data class DiagnosticSkillMastery(
    val skillId: Int = 0,
    val skillCode: String = "",
    val title: String = "",
    val topicId: Int? = null,
    val topicTitle: String = "",
    val mastery: Double = 0.0,
    val confidence: Double = 0.0,
    val attempts: Int = 0,
    val correct: Int = 0,
    val status: String = "not_assessed",
    val isPrerequisite: Boolean = false,
    val prerequisites: List<String> = emptyList(),
) {
    val statusLabel: String
        get() = when (status) {
            "strong" -> "Уверенно"
            "developing" -> "В процессе"
            "weak" -> "Нужно повторить"
            else -> "Ещё не проверяли"
        }
    val masteryPercent: Int get() = (mastery * 100.0).coerceIn(0.0, 100.0).let { Math.round(it).toInt() }
    val confidencePercent: Int get() = (confidence * 100.0).coerceIn(0.0, 100.0).let { Math.round(it).toInt() }
}

data class RecommendedTopic(
    val topicId: Int = 0,
    val title: String = "",
    val mastery: Double = 0.0,
    val priority: Int = 0,
    val estimatedMinutes: Int = 0,
) {
    val masteryPercent: Int get() = (mastery * 100.0).coerceIn(0.0, 100.0).let { Math.round(it).toInt() }
}

object DiagnosticText {
    fun overallLevel(level: String?): String = when (level) {
        "low" -> "Начальный уровень"
        "medium" -> "Средний уровень"
        "high" -> "Высокий уровень"
        else -> "Уровень не определён"
    }

    fun stopReason(reason: String?): String? = when (reason) {
        "confidence" -> "Диагностика остановилась раньше: оценка уже достаточно уверенная."
        "max_questions" -> "Диагностика завершена: достигнут лимит вопросов."
        "time_limit" -> "Диагностика завершена по времени."
        "insufficient_content" -> "Вопросы для уверенной оценки закончились."
        else -> null
    }

    fun confidenceLabel(label: String?): String? = when (label?.lowercase()) {
        "high" -> "высокая"
        "medium" -> "средняя"
        "low" -> "низкая"
        "высокая", "средняя", "низкая" -> label
        else -> null
    }

    fun gapRecommendation(gap: CriticalGap): String = gap.recommendation.ifBlank {
        if (gap.mastery < 0.45) {
            "Начни с темы «${gap.topicTitle.ifBlank { gap.title }}»: разбери правило и реши 2–3 базовых задания."
        } else {
            "Повтори навык «${gap.title}» на практике."
        }
    }
}

// ---------------------------------------------------------------------------
// History & mistakes
// ---------------------------------------------------------------------------

enum class HistoryType(val apiValue: String, val label: String, val plural: String) {
    TUTOR_SESSION("tutor_session", "С тьютором", "Занятия с тьютором"),
    TASK_ATTEMPT("task_attempt", "Задания", "Решённые задания"),
    DIAGNOSTIC("diagnostic", "Диагностика", "Диагностики");

    val iconLabel: String get() = label

    companion object {
        fun fromApi(value: String?): HistoryType? = when (value) {
            "tutor_session", "tutor", "session" -> TUTOR_SESSION
            "task_attempt", "attempt", "task" -> TASK_ATTEMPT
            "diagnostic", "diagnostics" -> DIAGNOSTIC
            else -> entries.firstOrNull { it.apiValue == value }
        }
    }
}

data class HistoryFilter(
    val type: HistoryType? = null,
    val result: String? = null,
    val search: String = "",
    val days: Int? = null,
    val limit: Int = 30,
    val offset: Int = 0,
)

data class HistoryItem(
    val id: String,
    val type: HistoryType,
    val title: String = "",
    val preview: String = "",
    val taskId: String? = null,
    val topicId: Int? = null,
    val topicTitle: String = "",
    val isCorrect: Boolean? = null,
    val result: String? = null,
    val resultLabel: String = "",
    val status: String? = null,
    val mode: String? = null,
    val hintsUsed: Int = 0,
    val attempts: Int = 0,
    val score: Double? = null,
    val durationMs: Long = 0,
    val createdAt: String? = null,
    val updatedAt: String? = null,
    val lastActivityAt: String? = null,
    val summary: String = "",
    val answeredCount: Int = 0,
    val correctCount: Int = 0,
    val readinessPercent: Int? = null,
    val verificationLabel: String? = null,
    val hasVerification: Boolean = false,
)

data class DiagnosticAnswerItem(
    val id: String = "",
    val position: Int = 0,
    val taskId: String? = null,
    val taskStatement: String = "",
    val topicTitle: String = "",
    val userAnswer: String = "",
    val correctAnswer: String = "",
    val isCorrect: Boolean? = null,
    val score: Double? = null,
    val errorType: String? = null,
    val responseTimeMs: Long? = null,
    val createdAt: String? = null,
)

data class HistoryPage(
    val items: List<HistoryItem> = emptyList(),
    val total: Int = 0,
    val historyLimited: Boolean = false,
    val historyDays: Int? = null,
    val limit: Int = 30,
    val offset: Int = 0,
    val effectivePlan: String? = null,
)

data class HistoryAttempt(
    val id: String = "",
    val answer: String = "",
    val reasoning: String = "",
    val isCorrect: Boolean? = null,
    val feedback: String = "",
    val errorType: String? = null,
    val createdAt: String? = null,
    val mode: String? = null,
    val source: String? = null,
    val score: Double? = null,
    val verification: Verification? = null,
)

data class HistoryMessage(
    val id: String = "",
    val role: String = "assistant",
    val kind: String = "",
    val content: String = "",
    val hint: String? = null,
    val explanation: String? = null,
    val nextQuestion: String? = null,
    val status: String? = null,
    val progress: Int? = null,
    val sources: List<TutorSource> = emptyList(),
    val evaluation: TutorEvaluation? = null,
    val verification: Verification? = null,
    val model: String? = null,
    val provider: String? = null,
    val promptVersion: String? = null,
    val responseTimeMs: Int? = null,
    val createdAt: String? = null,
) {
    val isUser: Boolean get() = role == "user"
    val isAssistant: Boolean get() = role == "assistant"
    val kindLabel: String
        get() = when (kind) {
            "hint" -> "Подсказка"
            "explanation" -> "Объяснение"
            "solution" -> "Разбор решения"
            "welcome" -> "Приветствие"
            "evaluation" -> "Проверка ответа"
            else -> ""
        }
}

data class HistoryDetail(
    val type: HistoryType,
    val id: String,
    val title: String = "",
    val taskId: String? = null,
    val taskStatement: String = "",
    val taskTopic: String = "",
    val sessionId: String? = null,
    val lastActivityAt: String? = null,
    val mode: String? = null,
    val status: String? = null,
    val createdAt: String? = null,
    val durationMs: Long = 0,
    val model: String? = null,
    val provider: String? = null,
    val promptVersion: String? = null,
    val hintsUsed: Int = 0,
    val attemptsCount: Int = 0,
    val isCorrect: Boolean? = null,
    val score: Double? = null,
    val answer: String? = null,
    val reasoning: String? = null,
    val normalizedAnswer: String? = null,
    val referenceAnswer: String? = null,
    val correctAnswer: String? = null,
    val feedback: String? = null,
    val errorType: String? = null,
    val solution: String? = null,
    val conceptExplanation: String? = null,
    val hintLadder: List<String> = emptyList(),
    val summary: String = "",
    val result: String? = null,
    val resultLabel: String = "",
    val messages: List<HistoryMessage> = emptyList(),
    val hints: List<String> = emptyList(),
    val attempts: List<HistoryAttempt> = emptyList(),
    val sources: List<TutorSource> = emptyList(),
    val verification: Verification? = null,
    val verificationResult: Verification? = null,
    val diagnostic: DiagnosticResult? = null,
    val diagnosticAnswers: List<DiagnosticAnswerItem> = emptyList(),
    val criticalGaps: List<CriticalGap> = emptyList(),
    val overallLevel: String? = null,
    val readinessPercent: Int? = null,
    val readinessLevel: String? = null,
    val confidence: String? = null,
    val confidenceLabel: String? = null,
    val stopReason: String? = null,
    val totalQuestions: Int = 0,
    val answeredCount: Int = 0,
    val correctCount: Int = 0,
    val abilityEstimate: Double? = null,
    val completedAt: String? = null,
    val planId: String? = null,
) {
    val reportSessionId: String? get() = sessionId?.takeIf { it.isNotBlank() } ?: id.takeIf { type == HistoryType.TUTOR_SESSION }
    val reportTaskId: String? get() = taskId?.takeIf { it.isNotBlank() }
}

data class MistakeItem(
    val id: String,
    val taskId: String = "",
    val topicId: Int? = null,
    val topicTitle: String = "",
    val subjectCode: String? = null,
    val errorType: String? = null,
    val statementPreview: String = "",
    val statement: String = "",
    val attemptsCount: Int = 1,
    val wrongCount: Int = 0,
    val status: String = "open",
    val lastAttemptAt: String? = null,
    val lastWrongAt: String? = null,
    val resolvedAt: String? = null,
    val resolved: Boolean = false,
    val recommendedAction: String = "",
) {
    val isOpen: Boolean get() = !resolved && status != "resolved" && status != "closed"
    val errorTypeLabel: String
        get() = when (errorType) {
            "conceptual" -> "Непонимание концепции"
            "computational" -> "Вычислительная ошибка"
            "careless" -> "Невнимательность"
            "incomplete" -> "Неполное решение"
            "format" -> "Ошибка формата"
            "knowledge_gap" -> "Пробел в знании"
            "application" -> "Применение правила"
            null, "" -> "Ошибка"
            else -> errorType
        }
}

// ---------------------------------------------------------------------------
// Family / parent cabinet
// ---------------------------------------------------------------------------

data class FamilyPermissions(
    val viewProgress: Boolean = true,
    val viewDiagnostics: Boolean = true,
    val viewPlan: Boolean = true,
    val viewTutorHistory: Boolean = true,
    val viewStatistics: Boolean = true,
    val receiveNotifications: Boolean = true,
)

data class FamilyLink(
    val id: String,
    val status: String,
    val myRole: String = "",
    val direction: String = "",
    val parentUserId: String? = null,
    val parentName: String = "",
    val parentEmail: String = "",
    val studentUserId: String? = null,
    val studentName: String = "",
    val studentEmail: String = "",
    val shareHistory: Boolean = true,
    val permissions: FamilyPermissions = FamilyPermissions(),
    val createdAt: String? = null,
    val requestedAt: String? = null,
    val acceptedAt: String? = null,
    val rejectedAt: String? = null,
    val revokedAt: String? = null,
) {
    val isActive: Boolean get() = status == "active"
    val isPending: Boolean get() = status == "pending_student" || status == "pending"
    val isRevoked: Boolean get() = status == "revoked"
    val isRejected: Boolean get() = status == "rejected"
    val statusLabel: String
        get() = when (status) {
            "active" -> "Подтверждена"
            "pending_student", "pending" -> "Ждёт подтверждения ученика"
            "rejected" -> "Отклонена"
            "revoked" -> "Отозвана"
            else -> "Заявка"
        }
}

data class FamilyChild(
    val studentId: String,
    val linkId: String? = null,
    val name: String = "",
    val email: String = "",
    val readinessPercent: Int? = null,
    val readinessLevel: String? = null,
    val readinessStatus: String? = null,
    val readinessBasis: String = "",
    val progressPercent: Int? = null,
    val tasksSolved: Int? = null,
    val attemptsCount: Int? = null,
    val accuracyPercent: Double? = null,
    val weakTopics: List<TopicProgress> = emptyList(),
    val criticalGaps: List<CriticalGap> = emptyList(),
    val unreadCount: Int = 0,
    val shareHistory: Boolean = true,
    val lastActivityAt: String? = null,
    val lastActivityTitle: String? = null,
    val lastActivityType: String? = null,
    val planProgressPercent: Int? = null,
    val planNextTitle: String? = null,
    val restricted: Boolean = false,
) {
    val initials: String get() = name.trim().take(1).uppercase().ifBlank { "У" }
    val readinessTitle: String
        get() = when {
            readinessPercent == null -> "Готовность: пока мало данных"
            readinessLevel == "high" -> "Высокая готовность"
            readinessLevel == "medium" -> "Средняя готовность"
            readinessLevel == "low" -> "Пока рано оценивать"
            else -> "Готовность по текущим данным"
        }
}

data class RecentActivity(
    val id: String = "",
    val type: String = "",
    val title: String = "",
    val preview: String = "",
    val createdAt: String? = null,
    val isCorrect: Boolean? = null,
)

data class ChildOverview(
    val childId: String = "",
    val name: String = "",
    val email: String = "",
    val linkId: String? = null,
    val readiness: ExamReadiness? = null,
    val readinessPercent: Int? = null,
    val readinessLevel: String? = null,
    val readinessStatus: String? = null,
    val summary: ProgressSummary? = null,
    val weakTopics: List<TopicProgress> = emptyList(),
    val criticalGaps: List<CriticalGap> = emptyList(),
    val planProgress: PlanProgress? = null,
    val planNextTitle: String? = null,
    val lastActivityAt: String? = null,
    val recentActivity: List<RecentActivity> = emptyList(),
    val recentAttempts: List<RecentAttempt> = emptyList(),
    val latestDiagnostic: ChildDiagnosticItem? = null,
    val plan: StudyPlan? = null,
    val mistakes: List<MistakeItem> = emptyList(),
    val mistakesCount: Int = 0,
    val openMistakesCount: Int = 0,
    val skills: List<DiagnosticSkillMastery> = emptyList(),
    val shareHistory: Boolean = true,
    val generatedAt: String? = null,
)

data class ChildDiagnosticItem(
    val id: String,
    val sessionId: String = "",
    val status: String = "completed",
    val createdAt: String? = null,
    val completedAt: String? = null,
    val readinessPercent: Int? = null,
    val readinessLevel: String? = null,
    val overallLevel: String? = null,
    val confidence: String? = null,
    val stopReason: String? = null,
    val correctCount: Int = 0,
    val answeredCount: Int = 0,
    val totalQuestions: Int = 0,
    val abilityEstimate: Double? = null,
    val summary: String = "",
) {
    val isCompleted: Boolean get() = status == "completed"
    val resultId: String get() = sessionId.ifBlank { id }
}

data class ReportDay(
    val date: LocalDate? = null,
    val rawDate: String = "",
    val attempts: Int = 0,
    val correct: Int = 0,
    val minutes: Int = 0,
    val accuracyPercent: Double = 0.0,
    val tutorSessions: Int = 0,
    val diagnosticAnswers: Int = 0,
    val totalEvents: Int = 0,
)

data class ReportStats(
    val tasksSolved: Int? = null,
    val attemptsCount: Int? = null,
    val accuracyPercent: Double? = null,
    val studyMinutes: Int? = null,
    val activeDays: Int? = null,
)

data class ChildReport(
    val childId: String = "",
    val childName: String = "",
    val periodDays: Int = 30,
    val periodStart: String? = null,
    val periodEnd: String? = null,
    val planCode: String? = null,
    val extended: Boolean = false,
    val generatedAt: String? = null,
    val summary: String = "",
    val readiness: ExamReadiness? = null,
    val weakTopics: List<TopicProgress> = emptyList(),
    val criticalGaps: List<CriticalGap> = emptyList(),
    val strengths: List<TopicProgress> = emptyList(),
    val recentActivity: List<ReportDay> = emptyList(),
    val planProgress: PlanProgress? = null,
    val latestDiagnostic: ChildDiagnosticItem? = null,
    val recommendations: List<String> = emptyList(),
    val stats: ReportStats? = null,
    val skills: List<DiagnosticSkillMastery> = emptyList(),
)

data class AppNotification(
    val id: String,
    val type: String = "",
    val title: String = "",
    val body: String = "",
    val data: Map<String, String> = emptyMap(),
    val readAt: String? = null,
    val createdAt: String? = null,
) {
    val isRead: Boolean get() = !readAt.isNullOrBlank()
}

data class NotificationsPage(
    val items: List<AppNotification> = emptyList(),
    val total: Int = 0,
    val unreadCount: Int = 0,
    val limit: Int = 30,
    val offset: Int = 0,
)

// ---------------------------------------------------------------------------
// Feedback / support / AI reports
// ---------------------------------------------------------------------------

data class FeedbackItem(
    val id: String,
    val category: String = "other",
    val message: String = "",
    val rating: Int? = null,
    val attachmentId: String? = null,
    val status: String = "new",
    val createdAt: String? = null,
    val updatedAt: String? = null,
) {
    val categoryLabel: String get() = SupportLabels.feedbackCategory(category)
    val statusLabel: String get() = SupportLabels.feedbackStatus(status)
}

data class ReviewItem(
    val id: String,
    val rating: Int = 0,
    val text: String? = null,
    val status: String = "published",
    val createdAt: String? = null,
    val updatedAt: String? = null,
)

data class SupportAttachment(
    val id: String,
    val filename: String = "",
    val contentType: String = "",
    val sizeBytes: Long = 0,
    val createdAt: String? = null,
)

data class TicketMessage(
    val id: String = "",
    val authorRole: String = "user",
    val body: String = "",
    val attachments: List<SupportAttachment> = emptyList(),
    val createdAt: String? = null,
) {
    val isAdmin: Boolean get() = authorRole == "admin"
}

data class AiReport(
    val id: String = "",
    val ticketId: String? = null,
    val ticketNumber: String? = null,
    val tutorSessionId: String? = null,
    val tutorMessageId: String? = null,
    val taskId: String? = null,
    val description: String? = null,
    val messageText: String = "",
    val sources: List<String> = emptyList(),
    val model: String? = null,
    val promptVersion: String? = null,
    val provider: String? = null,
    val messageCreatedAt: String? = null,
    val contextVersion: String? = null,
    val status: String = "new",
    val createdAt: String? = null,
    val updatedAt: String? = null,
) {
    val statusLabel: String get() = SupportLabels.aiReportStatus(status)
}

data class TicketListItem(
    val id: String,
    val ticketNumber: String = "",
    val category: String = "other",
    val subject: String = "",
    val status: String = "new",
    val priority: String = "normal",
    val createdAt: String? = null,
    val updatedAt: String? = null,
    val lastMessageAt: String? = null,
    val closedAt: String? = null,
    val messagesCount: Int = 0,
    val lastMessagePreview: String = "",
    val hasAttachments: Boolean = false,
    val taskId: String? = null,
    val tutorSessionId: String? = null,
    val aiErrorReportId: String? = null,
) {
    val categoryLabel: String get() = SupportLabels.ticketCategory(category)
    val statusLabel: String get() = SupportLabels.ticketStatus(status)
    val isClosed: Boolean get() = status == "closed"
}

data class TicketDetail(
    val id: String,
    val ticketNumber: String = "",
    val category: String = "other",
    val subject: String = "",
    val status: String = "new",
    val priority: String = "normal",
    val createdAt: String? = null,
    val updatedAt: String? = null,
    val lastMessageAt: String? = null,
    val closedAt: String? = null,
    val messagesCount: Int = 0,
    val lastMessagePreview: String = "",
    val hasAttachments: Boolean = false,
    val taskId: String? = null,
    val tutorSessionId: String? = null,
    val aiErrorReportId: String? = null,
    val messages: List<TicketMessage> = emptyList(),
    val attachments: List<SupportAttachment> = emptyList(),
    val aiReport: AiReport? = null,
) {
    val categoryLabel: String get() = SupportLabels.ticketCategory(category)
    val statusLabel: String get() = SupportLabels.ticketStatus(status)
    val isClosed: Boolean get() = status == "closed"
}

data class AiReportCreated(
    val report: AiReport = AiReport(),
    val ticketId: String = "",
    val ticketNumber: String = "",
)

data class SupportMeta(
    val ticketCategories: List<SupportOption> = emptyList(),
    val feedbackCategories: List<SupportOption> = emptyList(),
    val attachmentMaxBytes: Long = 5L * 1024 * 1024,
    val attachmentsPerMessage: Int = 3,
)

data class SupportOption(val value: String, val label: String)

object SupportLabels {
    val ticketCategoryFallback = listOf(
        SupportOption("improvement", "Улучшение"),
        SupportOption("bug", "Ошибка в приложении"),
        SupportOption("ai_answer", "Ошибка в ответе AI"),
        SupportOption("task_question", "Вопрос по заданию"),
        SupportOption("payment", "Оплата и подписка"),
        SupportOption("technical", "Техническая проблема"),
        SupportOption("other", "Другое"),
    )

    val feedbackCategoryFallback = listOf(
        SupportOption("suggestion", "Идея"),
        SupportOption("bug", "Ошибка"),
        SupportOption("content", "Контент"),
        SupportOption("other", "Другое"),
    )

    fun ticketCategory(value: String): String = when (value) {
        "improvement" -> "Улучшение"
        "bug" -> "Ошибка в приложении"
        "ai_answer" -> "Ошибка в ответе AI"
        "task_question" -> "Вопрос по заданию"
        "payment" -> "Оплата и подписка"
        "technical" -> "Техническая проблема"
        "other" -> "Другое"
        else -> "Обращение"
    }

    fun feedbackCategory(value: String): String = when (value) {
        "suggestion" -> "Идея"
        "bug" -> "Ошибка"
        "content" -> "Контент"
        "other" -> "Другое"
        else -> "Отзыв"
    }

    fun feedbackStatus(value: String): String = when (value) {
        "new" -> "Новое"
        "reviewed" -> "Рассмотрено"
        "archived" -> "В архиве"
        else -> "Отправлено"
    }

    fun ticketStatus(value: String): String = when (value) {
        "new" -> "Новое"
        "in_progress" -> "В работе"
        "waiting_user" -> "Ждёт твоего ответа"
        "resolved" -> "Решено"
        "closed" -> "Закрыто"
        else -> "В работе"
    }

    fun ticketPriority(value: String): String = when (value) {
        "low" -> "Низкий приоритет"
        "high" -> "Высокий приоритет"
        else -> "Обычный приоритет"
    }

    fun aiReportStatus(value: String): String = when (value) {
        "new" -> "На рассмотрении"
        "reviewed" -> "Проверено"
        "resolved" -> "Исправлено"
        "dismissed" -> "Отклонено"
        else -> "На рассмотрении"
    }
}

// ---------------------------------------------------------------------------
// Billing
// ---------------------------------------------------------------------------

data class BillingPlan(
    val code: String,
    val name: String = "",
    val description: String = "",
    val isCurrent: Boolean = false,
    val sortOrder: Int = 0,
    val priceMonthlyCents: Int? = null,
    val priceYearlyCents: Int? = null,
    val currency: String = "RUB",
    val trialDays: Int = 0,
    val features: Map<String, Boolean> = emptyMap(),
    val limits: Map<String, String> = emptyMap(),
    val pricingConfigured: Boolean = true,
    val googlePlayAvailable: Boolean = false,
    val isPopular: Boolean = false,
)

data class BillingPlans(
    val region: String = "RU",
    val currency: String = "RUB",
    val plans: List<BillingPlan> = emptyList(),
)

data class EffectivePlan(
    val code: String = "free",
    val name: String = "Бесплатный",
)

data class SubscriptionInfo(
    val id: String,
    val planCode: String = "",
    val planName: String = "",
    val status: String = "active",
    val billingPeriod: String = "monthly",
    val provider: String = "mock",
    val currentPeriodStart: String? = null,
    val currentPeriodEnd: String? = null,
    val trialEnd: String? = null,
    val cancelAtPeriodEnd: Boolean = false,
    val canceledAt: String? = null,
    val endedAt: String? = null,
    val autoRenew: Boolean = true,
    val lastPaymentStatus: String? = null,
    val createdAt: String? = null,
) {
    val isActive: Boolean get() = status == "active" || status == "trialing" || status == "past_due"
    val statusLabel: String
        get() = when (status) {
            "active" -> "Активна"
            "trialing" -> "Пробный период"
            "past_due" -> "Ожидает оплаты"
            "canceled" -> "Отменена"
            "expired" -> "Истекла"
            else -> "Подписка"
        }
    val periodLabel: String get() = if (billingPeriod == "yearly") "Год" else "Месяц"
    val providerLabel: String
        get() = when (provider) {
            "mock" -> "Локальная оплата (mock)"
            "google_play" -> "Google Play"
            "manual" -> "Ручная активация"
            else -> provider
        }
    val actionHint: String?
        get() = when {
            cancelAtPeriodEnd -> "Подписка не продлится после ${currentPeriodEnd?.let { "окончания периода" } ?: "конца периода"}. Доступ сохранится до конца оплаченного периода."
            status == "trialing" -> "Пробный период. Можно отменить в любой момент."
            status == "active" -> "Подписка продлевается автоматически."
            status == "expired" -> "Срок подписки истёк."
            else -> null
        }
}

data class UsageInfo(
    val used: Int = 0,
    val limit: Int? = null,
    val period: String = "day",
    val resetsAt: String? = null,
) {
    val unlimited: Boolean get() = limit == null
    val remaining: Int? get() = limit?.let { (it - used).coerceAtLeast(0) }
    val ratio: Float get() = limit?.takeIf { it > 0 }?.let { (used.toFloat() / it).coerceIn(0f, 1f) } ?: 0f
}

data class SubscriptionStatus(
    val effectivePlan: EffectivePlan = EffectivePlan(),
    val source: String = "free",
    val subscription: SubscriptionInfo? = null,
    val entitlementFeatures: Map<String, Boolean> = emptyMap(),
    val entitlementLimits: Map<String, String> = emptyMap(),
    val usage: Map<String, UsageInfo> = emptyMap(),
    val history: List<SubscriptionInfo> = emptyList(),
) {
    val sourceLabel: String
        get() = when (source) {
            "own" -> "Твоя подписка"
            "family" -> "Семейная подписка родителя"
            "free" -> "Бесплатный тариф"
            else -> "Тариф"
        }
}

data class PaymentInfo(
    val id: String,
    val provider: String = "mock",
    val amountCents: Int = 0,
    val currency: String = "RUB",
    val status: String = "succeeded",
    val createdAt: String? = null,
    val periodStart: String? = null,
    val periodEnd: String? = null,
    val failureReason: String? = null,
    val subscriptionId: String? = null,
    val planCode: String? = null,
    val planName: String? = null,
) {
    val statusLabel: String
        get() = when (status) {
            "succeeded" -> "Оплачено"
            "pending" -> "Ожидает оплаты"
            "failed" -> "Ошибка оплаты"
            "refunded" -> "Возврат"
            else -> "Платёж"
        }
    val providerLabel: String
        get() = when (provider) {
            "mock" -> "Локальная оплата"
            "google_play" -> "Google Play"
            "manual" -> "Ручная активация"
            else -> provider
        }
}

data class CheckoutResult(
    val provider: String = "mock",
    val requiresClientConfirmation: Boolean = false,
    val productId: String? = null,
    val planCode: String? = null,
    val period: String? = null,
    val subscription: SubscriptionInfo? = null,
    val payment: PaymentInfo? = null,
    val message: String = "",
    val subscriptionStatus: SubscriptionStatus? = null,
)

/** Quota metadata attached to `402 quota_exceeded` / `cost_limit_reached` errors. */
data class QuotaInfo(
    val metric: String = "",
    val limit: Int? = null,
    val period: String = "",
    val used: Int? = null,
    val resetsAt: String? = null,
    val upgradeRequired: Boolean = false,
    val message: String = "",
) {
    val metricLabel: String
        get() = when (metric) {
            "ai_messages" -> "сообщения тьютору"
            "diagnostics" -> "диагностики"
            "catalog_attempts" -> "решения заданий"
            else -> "действия"
        }
}

object BillingText {
    fun formatPrice(cents: Int?, currency: String = "RUB", period: String = "monthly"): String {
        if (cents == null) return "Цена не настроена"
        if (cents == 0) return "Бесплатно"
        val amount = cents / 100.0
        val whole = if (amount % 1.0 == 0.0) amount.toLong().toString() else String.format(java.util.Locale.US, "%.2f", amount).replace('.', ',')
        val cur = when (currency.uppercase()) {
            "RUB" -> "₽"
            "KZT" -> "₸"
            "USD" -> "$"
            "EUR" -> "€"
            else -> currency
        }
        val suffix = if (period == "yearly") " / год" else " / мес"
        return "$whole $cur$suffix"
    }

    fun formatCents(cents: Int, currency: String = "RUB"): String {
        if (cents == 0) return "0 ₽"
        val amount = cents / 100.0
        val whole = if (amount % 1.0 == 0.0) amount.toLong().toString() else String.format(java.util.Locale.US, "%.2f", amount).replace('.', ',')
        val cur = when (currency.uppercase()) {
            "RUB" -> "₽"
            "KZT" -> "₸"
            "USD" -> "$"
            "EUR" -> "€"
            else -> currency
        }
        return "$whole $cur"
    }

    fun featureLabel(key: String): String = when (key) {
        "advanced_analytics" -> "Расширенная аналитика"
        "priority_support" -> "Приоритетная поддержка"
        "family_reports" -> "Семейные отчёты"
        "all_subjects" -> "Все предметы"
        "full_ai_tutor" -> "Полный доступ к AI-тьютору"
        else -> key
    }

    fun limitLabel(key: String): String = when (key) {
        "ai_messages_per_day" -> "Сообщений тьютору в день"
        "ai_messages_per_month" -> "Сообщений тьютору в месяц"
        "diagnostics_per_month" -> "Диагностик в месяц"
        "catalog_attempts_per_day" -> "Решений заданий в день"
        "max_children" -> "Детей в семейном тарифе"
        "history_days" -> "Хранение истории, дней"
        "max_subjects" -> "Предметов"
        "ai_cost_per_day_usd" -> "Лимит расходов на AI в день"
        else -> key
    }

    fun usageMetricLabel(metric: String): String = when (metric) {
        "ai_messages" -> "Сообщения тьютору"
        "diagnostics" -> "Диагностики"
        "catalog_attempts" -> "Решения заданий"
        else -> metric
    }

    fun periodLabel(period: String): String = when (period) {
        "day" -> "за день"
        "month" -> "за месяц"
        "year" -> "за год"
        else -> ""
    }

    fun featureOrder(): List<String> = listOf(
        "full_ai_tutor", "advanced_analytics", "priority_support", "family_reports", "all_subjects",
    )

    fun limitOrder(): List<String> = listOf(
        "ai_messages_per_day", "ai_messages_per_month", "diagnostics_per_month",
        "catalog_attempts_per_day", "max_children", "history_days", "max_subjects",
    )
}

// ---------------------------------------------------------------------------
// Home / profile quick entries
// ---------------------------------------------------------------------------

data class HistorySummary(
    val totalSessions: Int = 0,
    val totalAttempts: Int = 0,
    val totalDiagnostics: Int = 0,
    val historyLimited: Boolean = false,
)
