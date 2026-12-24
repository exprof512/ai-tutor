package ru.examtutor.domain.repository

import ru.examtutor.domain.model.AiReport
import ru.examtutor.domain.model.AiReportCreated
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.BillingPlan
import ru.examtutor.domain.model.BillingPlans
import ru.examtutor.domain.model.CheckoutResult
import ru.examtutor.domain.model.ChildDiagnosticItem
import ru.examtutor.domain.model.ChildOverview
import ru.examtutor.domain.model.ChildReport
import ru.examtutor.domain.model.DiagnosticResult
import ru.examtutor.domain.model.FamilyChild
import ru.examtutor.domain.model.FamilyLink
import ru.examtutor.domain.model.FamilyPermissions
import ru.examtutor.domain.model.FeedbackItem
import ru.examtutor.domain.model.HistoryDetail
import ru.examtutor.domain.model.HistoryFilter
import ru.examtutor.domain.model.HistoryPage
import ru.examtutor.domain.model.HistoryType
import ru.examtutor.domain.model.MistakeItem
import ru.examtutor.domain.model.NotificationsPage
import ru.examtutor.domain.model.PaymentInfo
import ru.examtutor.domain.model.ProgressSnapshot
import ru.examtutor.domain.model.ReviewItem
import ru.examtutor.domain.model.StudyPlan
import ru.examtutor.domain.model.SubscriptionStatus
import ru.examtutor.domain.model.SupportAttachment
import ru.examtutor.domain.model.SupportMeta
import ru.examtutor.domain.model.TicketDetail
import ru.examtutor.domain.model.TicketListItem

/** History, mistakes and AI error reports available to a student (and to a parent for a child). */
interface HistoryRepository {
    suspend fun history(filter: HistoryFilter = HistoryFilter()): AppResult<HistoryPage>
    suspend fun detail(type: HistoryType, id: String): AppResult<HistoryDetail>
    suspend fun mistakes(): AppResult<List<MistakeItem>>
    suspend fun resolveMistake(id: String): AppResult<Unit>
    suspend fun reportAiError(
        tutorSessionId: String,
        tutorMessageId: String,
        description: String,
    ): AppResult<AiReportCreated>
    suspend fun aiReportsMine(): AppResult<List<AiReport>>
    /** Удалить диалог тьютора (только владелец). */
    suspend fun deleteTutorSession(sessionId: String): AppResult<Unit>
}

/** Family links, parent cabinet data and notifications. */
interface FamilyRepository {
    suspend fun links(): AppResult<List<FamilyLink>>
    suspend fun requestLink(studentEmail: String): AppResult<FamilyLink>
    suspend fun respond(linkId: String, accept: Boolean, shareHistory: Boolean): AppResult<FamilyLink>
    suspend fun updatePermissions(linkId: String, shareHistory: Boolean): AppResult<FamilyLink>
    suspend fun revoke(linkId: String): AppResult<Unit>

    suspend fun children(): AppResult<List<FamilyChild>>
    suspend fun childOverview(studentId: String): AppResult<ChildOverview>
    suspend fun childProgress(studentId: String): AppResult<ProgressSnapshot>
    suspend fun childDiagnostics(studentId: String): AppResult<List<ChildDiagnosticItem>>
    suspend fun childDiagnostic(studentId: String, sessionId: String): AppResult<DiagnosticResult>
    suspend fun childPlan(studentId: String): AppResult<StudyPlan?>
    suspend fun childHistory(studentId: String, filter: HistoryFilter = HistoryFilter()): AppResult<HistoryPage>
    suspend fun childHistoryDetail(studentId: String, type: HistoryType, id: String): AppResult<HistoryDetail>
    suspend fun childMistakes(studentId: String): AppResult<List<MistakeItem>>
    suspend fun childReport(studentId: String, days: Int = 30): AppResult<ChildReport>

    suspend fun notifications(limit: Int = 30): AppResult<NotificationsPage>
    suspend fun markNotificationRead(id: String): AppResult<Unit>
    suspend fun markAllNotificationsRead(): AppResult<Unit>
}

/** Feedback, reviews, support tickets, attachments and AI reports. */
interface SupportRepository {
    suspend fun createFeedback(category: String, message: String, rating: Int? = null, attachmentId: String? = null): AppResult<FeedbackItem>
    suspend fun feedbackMine(): AppResult<List<FeedbackItem>>
    suspend fun createReview(rating: Int, text: String?): AppResult<ReviewItem>
    suspend fun reviewsMine(): AppResult<List<ReviewItem>>
    suspend fun deleteReview(id: String): AppResult<Unit>

    suspend fun uploadAttachment(bytes: ByteArray, filename: String, mimeType: String): AppResult<SupportAttachment>
    suspend fun createTicket(
        category: String,
        subject: String,
        message: String,
        attachmentIds: List<String> = emptyList(),
        taskId: String? = null,
        tutorSessionId: String? = null,
    ): AppResult<TicketDetail>
    suspend fun tickets(): AppResult<List<TicketListItem>>
    suspend fun ticket(id: String): AppResult<TicketDetail>
    suspend fun replyTicket(id: String, message: String, attachmentIds: List<String> = emptyList()): AppResult<Unit>
    suspend fun closeTicket(id: String): AppResult<Unit>
    suspend fun meta(): AppResult<SupportMeta>
}

/** Subscription plans, checkout and payments (mock provider locally, Google Play when configured). */
interface BillingRepository {
    suspend fun plans(region: String = "RU"): AppResult<BillingPlans>
    suspend fun subscription(): AppResult<SubscriptionStatus>
    suspend fun checkout(planCode: String, period: String, region: String? = null): AppResult<CheckoutResult>
    suspend fun cancel(subscriptionId: String, immediate: Boolean = false): AppResult<SubscriptionStatus>
    suspend fun resume(subscriptionId: String): AppResult<SubscriptionStatus>
    suspend fun restore(): AppResult<SubscriptionStatus>
    suspend fun payments(): AppResult<List<PaymentInfo>>
}
