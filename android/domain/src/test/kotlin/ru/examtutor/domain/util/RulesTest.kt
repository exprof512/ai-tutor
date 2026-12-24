package ru.examtutor.domain.util

import com.google.common.truth.Truth.assertThat
import org.junit.Test
import ru.examtutor.domain.model.AnswerFormat
import ru.examtutor.domain.model.DiagnosticStatus
import ru.examtutor.domain.model.ExamReadiness
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.MessageKind
import ru.examtutor.domain.model.MessageRole
import ru.examtutor.domain.model.ReadinessStatus
import ru.examtutor.domain.model.TaskMode
import ru.examtutor.domain.model.TutorMessage
import ru.examtutor.domain.model.TutorMode
import ru.examtutor.domain.model.TutorSession
import ru.examtutor.domain.model.TutorStatus
import java.time.LocalDate

class RulesTest {

    @Test fun `plural handles Russian endings`() {
        assertThat(ReadinessText.plural(1, "попытка", "попытки", "попыток")).isEqualTo("попытка")
        assertThat(ReadinessText.plural(2, "попытка", "попытки", "попыток")).isEqualTo("попытки")
        assertThat(ReadinessText.plural(5, "попытка", "попытки", "попыток")).isEqualTo("попыток")
        assertThat(ReadinessText.plural(11, "попытка", "попытки", "попыток")).isEqualTo("попыток")
        assertThat(ReadinessText.plural(21, "попытка", "попытки", "попыток")).isEqualTo("попытка")
        assertThat(ReadinessText.plural(22, "попытка", "попытки", "попыток")).isEqualTo("попытки")
        assertThat(ReadinessText.plural(25, "попытка", "попытки", "попыток")).isEqualTo("попыток")
    }

    @Test fun `missing items explain all three requirements`() {
        val readiness = ExamReadiness(
            status = ReadinessStatus.INSUFFICIENT_DATA,
            dataPoints = 4,
            minDataPoints = 10,
            topicsCovered = 1,
            minTopics = 3,
            diagnosticCompleted = false,
        )
        assertThat(ReadinessText.missingItems(readiness)).containsExactly(
            "Пройти диагностику",
            "Ещё 6 попыток",
            "Ещё 2 темы",
        ).inOrder()
    }

    @Test fun `missing items is empty when thresholds are met`() {
        val readiness = ExamReadiness(
            status = ReadinessStatus.AVAILABLE,
            percent = 65,
            dataPoints = 12,
            topicsCovered = 4,
            diagnosticCompleted = true,
        )
        assertThat(ReadinessText.missingItems(readiness)).isEmpty()
        assertThat(ReadinessText.isAvailable(readiness)).isTrue()
        assertThat(ReadinessText.headline(readiness)).isEqualTo("65%")
    }

    @Test fun `unavailable readiness never shows a percent`() {
        val readiness = ExamReadiness(status = ReadinessStatus.INSUFFICIENT_DATA, percent = null)
        assertThat(ReadinessText.isAvailable(readiness)).isFalse()
        assertThat(ReadinessText.headline(readiness)).isEqualTo(ReadinessText.INSUFFICIENT_TITLE)
        assertThat(ReadinessText.headline(readiness)).doesNotContain("%")
        assertThat(ReadinessText.disclaimer(readiness)).contains("не является прогнозом")
    }

    @Test fun `readiness progress bars are clamped`() {
        val low = ExamReadiness(dataPoints = 2, minDataPoints = 10, topicsCovered = 7, minTopics = 3)
        assertThat(ReadinessText.attemptsProgress(low)).isWithin(1e-6f).of(0.2f)
        assertThat(ReadinessText.topicsProgress(low)).isEqualTo(1f)
        val high = low.copy(dataPoints = 99)
        assertThat(ReadinessText.attemptsProgress(high)).isEqualTo(1f)
    }

    @Test fun `answer validation rejects empty and too long answers`() {
        assertThat(AnswerUtils.validate("")).isNotNull()
        assertThat(AnswerUtils.validate("   ")).isNotNull()
        assertThat(AnswerUtils.validate("16,12")).isNull()
        assertThat(AnswerUtils.validate("x".repeat(AnswerUtils.MAX_LENGTH + 1))).isNotNull()
    }

    @Test fun `correct answer display uses comma for decimals`() {
        assertThat(AnswerUtils.displayCorrectAnswer("16.12", AnswerFormat.DECIMAL)).isEqualTo("16,12")
        assertThat(AnswerUtils.displayCorrectAnswer("341", AnswerFormat.TEXT)).isEqualTo("341")
        assertThat(AnswerUtils.formatPercent(58.34)).isEqualTo("58,3%")
        assertThat(AnswerUtils.formatScore(2.0)).isEqualTo("2")
    }

    @Test fun `tutor modes and limits follow the contract`() {
        val practice = TutorSession(
            id = "s",
            mode = TutorMode.PRACTICE,
            status = TutorStatus.ACTIVE,
            task = null,
            hintsUsed = 1,
            canHint = false,
            attempts = 1,
            attemptsLimit = 3,
            helpLimit = 2,
        )
        assertThat(TutorRules.canInteract(practice)).isTrue()
        assertThat(TutorRules.hintDisabled(practice, hintLimitHit = false)).isTrue()
        assertThat(TutorRules.explainDisabled(practice, explainUsed = false, explainLimitHit = false)).isFalse()
        assertThat(
            TutorRules.explainDisabled(practice.copy(canExplain = false), explainUsed = true, explainLimitHit = false),
        ).isTrue()
        assertThat(
            TutorRules.hintDisabled(
                practice.copy(mode = TutorMode.LEARNING, canHint = true),
                hintLimitHit = false,
            ),
        ).isFalse()
        assertThat(TutorRules.attemptsLeft(practice)).isEqualTo(2)
        assertThat(TutorRules.helpLeft(practice)).isEqualTo(1)
    }

    @Test fun `tutor finished state blocks input and explains statuses`() {
        val solved = TutorSession(id = "s", mode = TutorMode.LEARNING, status = TutorStatus.SOLVED, task = null)
        assertThat(TutorRules.isFinished(solved)).isTrue()
        assertThat(TutorRules.inputDisabled(solved)).isTrue()
        assertThat(TutorRules.statusBannerTitle(TutorStatus.SOLVED)).contains("решена")
        assertThat(TutorRules.statusBannerTitle(TutorStatus.SOLUTION_SHOWN)).contains("Разбор")
        assertThat(TutorRules.kindLabel(MessageKind.HINT)).isEqualTo("Подсказка")
        assertThat(TutorRules.kindLabel(MessageKind.TEXT)).isNull()
    }

    @Test fun `message helpers distinguish roles and kinds`() {
        val user = TutorMessage(id = "1", role = MessageRole.USER, kind = MessageKind.TEXT, content = "2")
        val assistant = TutorMessage(id = "2", role = MessageRole.ASSISTANT, kind = MessageKind.EXPLANATION, content = "x")
        assertThat(user.isUser).isTrue()
        assertThat(assistant.isUser).isFalse()
    }

    @Test fun `diagnostic rules format timer and urgency`() {
        assertThat(DiagnosticRules.timerText(900)).isEqualTo("15:00")
        assertThat(DiagnosticRules.timerText(59)).isEqualTo("00:59")
        assertThat(DiagnosticRules.timerText(-3)).isEqualTo("00:00")
        assertThat(DiagnosticRules.isUrgent(59)).isTrue()
        assertThat(DiagnosticRules.isUrgent(60)).isFalse()
        assertThat(DiagnosticRules.isCompleted(DiagnosticStatus.COMPLETED)).isTrue()
        assertThat(DiagnosticRules.isCompleted(DiagnosticStatus.IN_PROGRESS)).isFalse()
    }

    @Test fun `task labels and exam targets are consistent`() {
        assertThat(TaskLabels.difficultyLabel(1)).isEqualTo("Базовая")
        assertThat(TaskLabels.difficultyLabel(3)).isEqualTo("Средняя")
        assertThat(TaskLabels.difficultyLabel(5)).isEqualTo("Высокая")
        assertThat(TaskLabels.modeLabel(TaskMode.EXAM)).isEqualTo("Экзамен")
        assertThat(TaskLabels.errorTypeLabel("calculation")).contains("Вычислительная")
        assertThat(ExamRules.validateTarget(ExamType.OGE, 31)).isNull()
        assertThat(ExamRules.validateTarget(ExamType.OGE, 32)).isNotNull()
        assertThat(ExamRules.validateTarget(ExamType.EGE, 32)).isNull()
    }

    @Test fun `dates are parsed and formatted for the Russian UI`() {
        val date = LocalDate.of(2027, 6, 23)
        assertThat(DateText.toIsoDate(date)).isEqualTo("2027-06-23")
        assertThat(DateText.parseIsoDate("2027-06-23T10:00:00Z")).isEqualTo(date)
        assertThat(DateText.formatDateRu(date)).contains("июня 2027")
        assertThat(DateText.daysUntil(date, LocalDate.of(2027, 6, 20))).isEqualTo(3L)
    }
}
