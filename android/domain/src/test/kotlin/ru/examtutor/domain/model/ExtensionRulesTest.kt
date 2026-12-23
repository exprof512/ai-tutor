package ru.examtutor.domain.model

import com.google.common.truth.Truth.assertThat
import org.junit.Test

/** Pure formatting rules of the Extension v2 features (verification, billing, diagnostics, history). */
class ExtensionRulesTest {

    // ---- Verification ---------------------------------------------------------------------

    @Test fun `verification method labels match the contract wording`() {
        assertThat(VerificationText.methodLabel("official_reference")).isEqualTo("Проверено по официальному эталону")
        assertThat(VerificationText.methodLabel("reference_answer")).isEqualTo("Проверено по эталонному ответу")
        assertThat(VerificationText.methodLabel("programmatic")).isEqualTo("Проверено программно")
        assertThat(VerificationText.methodLabel("rule_based")).isEqualTo("Подтверждено учебным источником")
        assertThat(VerificationText.methodLabel("rag_source")).isEqualTo("Подтверждено учебным источником")
        assertThat(VerificationText.methodLabel("ai_review")).isEqualTo("Оценено AI")
        assertThat(VerificationText.methodLabel("manual_review")).isEqualTo("Проверено экспертом")
        assertThat(VerificationText.methodLabel("unverified")).isEqualTo("Требует дополнительной проверки")
    }

    @Test fun `verification confidence formats as percent and never invents 100`() {
        assertThat(Verification(confidence = 0.97, method = "programmatic").confidencePercent).isEqualTo(97)
        assertThat(Verification(confidence = 0.55, method = "ai_review").confidencePercent).isEqualTo(55)
        assertThat(Verification(confidence = 0.955, method = "reference_answer").confidencePercent).isEqualTo(96)
        assertThat(Verification(confidence = 97.0).confidencePercent).isEqualTo(97)
        assertThat(Verification(confidence = null).confidencePercent).isNull()
        assertThat(VerificationText.confidenceText(0.6)).isEqualTo("60%")
        assertThat(VerificationText.confidenceText(null)).isNull()
    }

    @Test fun `verification headline prefers server status label and falls back to method`() {
        assertThat(Verification(statusLabel = "Проверено программно", method = "programmatic").headline)
            .isEqualTo("Проверено программно")
        assertThat(Verification(method = "unverified").headline).isEqualTo("Требует дополнительной проверки")
        assertThat(Verification().hasData).isFalse()
        assertThat(Verification(method = "programmatic").hasData).isTrue()
    }

    @Test fun `verification disclaimer is honest for AI and unverified results`() {
        assertThat(VerificationText.disclaimer(Verification(method = "ai_review"))).contains("не гарантирует")
        assertThat(VerificationText.disclaimer(Verification(method = "unverified"))).contains("перепроверить")
        assertThat(VerificationText.disclaimer(Verification(method = "programmatic", requiresManualReview = true)))
            .contains("ручную проверку")
        assertThat(VerificationText.disclaimer(Verification(method = "reference_answer"))).doesNotContain("100")
    }

    // ---- Diagnostics ----------------------------------------------------------------------

    @Test fun `diagnostic text helpers map levels stop reasons and confidence`() {
        assertThat(DiagnosticText.overallLevel("low")).isEqualTo("Начальный уровень")
        assertThat(DiagnosticText.overallLevel("medium")).isEqualTo("Средний уровень")
        assertThat(DiagnosticText.overallLevel("high")).isEqualTo("Высокий уровень")
        assertThat(DiagnosticText.overallLevel(null)).isEqualTo("Уровень не определён")

        assertThat(DiagnosticText.stopReason("confidence")).contains("уверенная")
        assertThat(DiagnosticText.stopReason("max_questions")).contains("лимит вопросов")
        assertThat(DiagnosticText.stopReason("time_limit")).contains("времени")
        assertThat(DiagnosticText.stopReason("something_new")).isNull()

        assertThat(DiagnosticText.confidenceLabel("high")).isEqualTo("высокая")
        assertThat(DiagnosticText.confidenceLabel("medium")).isEqualTo("средняя")
        assertThat(DiagnosticText.confidenceLabel("low")).isEqualTo("низкая")
        assertThat(DiagnosticText.confidenceLabel("высокая")).isEqualTo("высокая")
        assertThat(DiagnosticText.confidenceLabel(null)).isNull()
    }

    @Test fun `critical gap recommendation falls back to an actionable sentence`() {
        val gap = CriticalGap(title = "Квадратные уравнения", topicTitle = "Уравнения", mastery = 0.2)
        assertThat(DiagnosticText.gapRecommendation(gap)).contains("Уравнения")
        val withText = gap.copy(recommendation = "Повтори формулу дискриминанта.")
        assertThat(DiagnosticText.gapRecommendation(withText)).isEqualTo("Повтори формулу дискриминанта.")
    }

    @Test fun `skill mastery exposes percent and honest status labels`() {
        val skill = DiagnosticSkillMastery(mastery = 0.72, confidence = 0.84, status = "developing")
        assertThat(skill.masteryPercent).isEqualTo(72)
        assertThat(skill.confidencePercent).isEqualTo(84)
        assertThat(skill.statusLabel).isEqualTo("В процессе")
        assertThat(DiagnosticSkillMastery(status = "not_assessed").statusLabel).isEqualTo("Ещё не проверяли")
    }

    // ---- History --------------------------------------------------------------------------

    @Test fun `history type parses canonical and legacy activity names`() {
        assertThat(HistoryType.fromApi("tutor_session")).isEqualTo(HistoryType.TUTOR_SESSION)
        assertThat(HistoryType.fromApi("tutor")).isEqualTo(HistoryType.TUTOR_SESSION)
        assertThat(HistoryType.fromApi("task_attempt")).isEqualTo(HistoryType.TASK_ATTEMPT)
        assertThat(HistoryType.fromApi("diagnostic")).isEqualTo(HistoryType.DIAGNOSTIC)
        assertThat(HistoryType.fromApi("unknown")).isNull()
        assertThat(HistoryType.fromApi("tutor_session")?.apiValue).isEqualTo("tutor_session")
    }

    @Test fun `history detail exposes reportable session id only for tutor sessions`() {
        val tutor = HistoryDetail(type = HistoryType.TUTOR_SESSION, id = "s1", taskId = "t1")
        assertThat(tutor.reportSessionId).isEqualTo("s1")
        assertThat(tutor.reportTaskId).isEqualTo("t1")
        val attempt = HistoryDetail(type = HistoryType.TASK_ATTEMPT, id = "a1")
        assertThat(attempt.reportSessionId).isNull()
    }

    // ---- Billing --------------------------------------------------------------------------

    @Test fun `price formatter shows missing price explicitly`() {
        assertThat(BillingText.formatPrice(null, "RUB", "monthly")).isEqualTo("Цена не настроена")
        assertThat(BillingText.formatPrice(0, "RUB", "monthly")).isEqualTo("Бесплатно")
        assertThat(BillingText.formatPrice(49_900, "RUB", "monthly")).isEqualTo("499 ₽ / мес")
        assertThat(BillingText.formatPrice(399_000, "RUB", "yearly")).isEqualTo("3990 ₽ / год")
        assertThat(BillingText.formatPrice(1_999, "USD", "monthly")).isEqualTo("19,99 $ / мес")
        assertThat(BillingText.formatCents(49_900, "RUB")).isEqualTo("499 ₽")
    }

    @Test fun `usage info computes remaining and ratio safely`() {
        val usage = UsageInfo(used = 15, limit = 15, period = "day")
        assertThat(usage.remaining).isEqualTo(0)
        assertThat(usage.ratio).isWithin(0.001f).of(1f)
        assertThat(UsageInfo(used = 3, limit = 15).ratio).isWithin(0.001f).of(0.2f)
        assertThat(UsageInfo(used = 100, limit = null).unlimited).isTrue()
        assertThat(UsageInfo(used = 100, limit = null).ratio).isEqualTo(0f)
    }

    @Test fun `subscription hints explain cancellation and trialing states`() {
        val canceling = SubscriptionInfo(id = "s", status = "active", cancelAtPeriodEnd = true, currentPeriodEnd = "2027-01-01T00:00:00Z")
        assertThat(canceling.actionHint).contains("не продлится")
        assertThat(SubscriptionInfo(id = "s", status = "trialing").actionHint).contains("Пробный период")
        assertThat(SubscriptionInfo(id = "s", status = "active").actionHint).contains("продлевается")
        assertThat(SubscriptionInfo(id = "s", status = "active").isActive).isTrue()
        assertThat(SubscriptionInfo(id = "s", status = "expired").isActive).isFalse()
    }

    @Test fun `checkout provider and quota labels are truthful`() {
        val checkout = CheckoutResult(provider = "google_play", requiresClientConfirmation = true)
        assertThat(checkout.provider).isEqualTo("google_play")
        assertThat(checkout.requiresClientConfirmation).isTrue()
        assertThat(QuotaInfo(metric = "ai_messages").metricLabel).isEqualTo("сообщения тьютору")
        assertThat(BillingText.limitLabel("ai_messages_per_day")).isEqualTo("Сообщений тьютору в день")
        assertThat(BillingText.featureLabel("family_reports")).isEqualTo("Семейные отчёты")
    }

    // ---- Family / support -----------------------------------------------------------------

    @Test fun `family link status labels and flags are explicit`() {
        val pending = FamilyLink(id = "l1", status = "pending_student")
        assertThat(pending.isPending).isTrue()
        assertThat(pending.isActive).isFalse()
        assertThat(pending.statusLabel).contains("Ждёт подтверждения")
        assertThat(FamilyLink(id = "l2", status = "active").isActive).isTrue()
        assertThat(FamilyLink(id = "l3", status = "revoked").isRevoked).isTrue()
    }

    @Test fun `support labels cover ticket states and categories`() {
        assertThat(SupportLabels.ticketStatus("waiting_user")).isEqualTo("Ждёт твоего ответа")
        assertThat(SupportLabels.ticketStatus("closed")).isEqualTo("Закрыто")
        assertThat(SupportLabels.ticketCategory("ai_answer")).isEqualTo("Ошибка в ответе AI")
        assertThat(SupportLabels.feedbackCategory("suggestion")).isEqualTo("Идея")
        assertThat(SupportLabels.aiReportStatus("resolved")).isEqualTo("Исправлено")
    }

    @Test fun `user role helpers distinguish parent from student`() {
        assertThat(User(id = "1", email = "p@example.com", displayName = "P", role = "parent").isParent).isTrue()
        assertThat(User(id = "2", email = "s@example.com", displayName = "S").isStudent).isTrue()
        assertThat(User(id = "3", email = "s@example.com", displayName = "S").isParent).isFalse()
    }
}
