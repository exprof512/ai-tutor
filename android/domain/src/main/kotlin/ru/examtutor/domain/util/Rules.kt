package ru.examtutor.domain.util

import ru.examtutor.domain.model.AnswerFormat
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.DiagnosticStatus
import ru.examtutor.domain.model.ExamReadiness
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.MessageKind
import ru.examtutor.domain.model.ReadinessStatus
import ru.examtutor.domain.model.Task
import ru.examtutor.domain.model.TaskMode
import ru.examtutor.domain.model.TaskType
import ru.examtutor.domain.model.TutorMode
import ru.examtutor.domain.model.TutorSession
import ru.examtutor.domain.model.TutorStatus
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeParseException
import java.util.Locale

/** Valid ranges and presets from docs/API.md (PUT /users/me/profile). */
object ExamRules {
    val OGE_SCORE_RANGE = 4..31
    val EGE_SCORE_RANGE = 7..32
    val DAILY_MINUTES_RANGE = 15..240
    val DAILY_MINUTE_PRESETS = listOf(30, 45, 60, 90)

    fun scoreRange(examType: ExamType): IntRange =
        if (examType == ExamType.OGE) OGE_SCORE_RANGE else EGE_SCORE_RANGE

    fun defaultTarget(examType: ExamType): Int = if (examType == ExamType.OGE) 24 else 20

    fun scorePresets(examType: ExamType): List<Int> =
        if (examType == ExamType.OGE) listOf(16, 24, 31) else listOf(12, 20, 32)

    fun defaultDailyMinutes(): Int = 45

    fun defaultExamDate(today: LocalDate): LocalDate = today.plusMonths(6)

    fun maxExamDate(today: LocalDate): LocalDate = today.plusYears(2)

    fun validateTarget(examType: ExamType, target: Int): String? {
        val range = scoreRange(examType)
        return if (target in range) null
        else "Целевой балл для ${examType.label}: от ${range.first} до ${range.last}."
    }

    fun validateDailyMinutes(minutes: Int): String? =
        if (minutes in DAILY_MINUTES_RANGE) null
        else "Время в день — от ${DAILY_MINUTES_RANGE.first} до ${DAILY_MINUTES_RANGE.last} минут."

    /** exam_date is optional; when present it must be in the future and no more than 2 years ahead. */
    fun validateExamDate(date: LocalDate?, today: LocalDate): String? {
        if (date == null) return null
        if (!date.isAfter(today)) return "Дата экзамена должна быть в будущем."
        if (date.isAfter(maxExamDate(today))) return "Дата экзамена должна быть не позже чем через 2 года."
        return null
    }

    fun targetLabel(examType: ExamType): String =
        if (examType == ExamType.OGE) "первичных баллов ОГЭ" else "первичных баллов ЕГЭ"
}

/** Human-friendly readiness copy + "what is missing" checklist. Pure functions, unit-tested. */
object ReadinessText {
    const val INSUFFICIENT_TITLE = "Пока недостаточно данных для оценки готовности"

    fun levelLabel(level: String?): String = when (level) {
        "low" -> "Низкая"
        "medium" -> "Средняя"
        "high" -> "Высокая"
        else -> "—"
    }

    fun levelDescription(level: String?): String = when (level) {
        "low" -> "Есть база, но до уверенного результата ещё далеко. Следуй плану."
        "medium" -> "Хороший темп. Продолжай закрывать зоны роста."
        "high" -> "Отличный уровень по текущим данным. Закрепляй результат."
        else -> ""
    }

    fun plural(n: Int, one: String, few: String, many: String): String {
        val mod10 = n % 10
        val mod100 = n % 100
        return when {
            mod10 == 1 && mod100 != 11 -> one
            mod10 in 2..4 && mod100 !in 12..14 -> few
            else -> many
        }
    }

    /** Checklist items explaining what is still required for a calculated readiness indicator. */
    fun missingItems(readiness: ExamReadiness): List<String> {
        val items = mutableListOf<String>()
        if (!readiness.diagnosticCompleted) items += "Пройти диагностику"
        val attemptsLeft = (readiness.minDataPoints - readiness.dataPoints).coerceAtLeast(0)
        if (attemptsLeft > 0) {
            items += "Ещё $attemptsLeft ${plural(attemptsLeft, "попытка", "попытки", "попыток")}"
        }
        val topicsLeft = (readiness.minTopics - readiness.topicsCovered).coerceAtLeast(0)
        if (topicsLeft > 0) {
            items += "Ещё $topicsLeft ${plural(topicsLeft, "тема", "темы", "тем")}"
        }
        return items
    }

    fun isAvailable(readiness: ExamReadiness): Boolean =
        readiness.status == ReadinessStatus.AVAILABLE && readiness.percent != null

    fun headline(readiness: ExamReadiness): String =
        if (isAvailable(readiness)) "${readiness.percent}%" else INSUFFICIENT_TITLE

    fun basis(readiness: ExamReadiness): String = readiness.basis.ifBlank {
        if (isAvailable(readiness)) "Ориентир по текущим результатам, а не гарантия балла на экзамене."
        else "Нужно больше данных: ${missingItems(readiness).joinToString(", ").lowercase()}."
    }

    fun disclaimer(readiness: ExamReadiness): String = readiness.disclaimer.ifBlank {
        "Прогноз готовности не является прогнозом экзаменационного балла."
    }

    fun attemptsProgress(readiness: ExamReadiness): Float =
        if (readiness.minDataPoints <= 0) 0f
        else (readiness.dataPoints.toFloat() / readiness.minDataPoints).coerceIn(0f, 1f)

    fun topicsProgress(readiness: ExamReadiness): Float =
        if (readiness.minTopics <= 0) 0f
        else (readiness.topicsCovered.toFloat() / readiness.minTopics).coerceIn(0f, 1f)
}

/** Answer input helpers shared by the task, diagnostic and tutor flows. */
object AnswerUtils {
    const val MAX_LENGTH = 1000

    fun validate(answer: String): String? {
        val value = answer.trim()
        return when {
            value.isEmpty() -> "Введи ответ, чтобы продолжить."
            value.length > MAX_LENGTH -> "Ответ слишком длинный: максимум $MAX_LENGTH символов."
            else -> null
        }
    }

    fun forSubmit(answer: String): String = answer.trim()

    /** Canonical answers use a dot for decimals; Russian students expect a comma in the UI. */
    fun displayCorrectAnswer(answer: String, format: AnswerFormat): String =
        if (format == AnswerFormat.DECIMAL) answer.replace('.', ',') else answer

    fun formatScore(score: Double): String {
        val rounded = Math.round(score * 10.0) / 10.0
        return if (rounded == rounded.toLong().toDouble()) rounded.toLong().toString()
        else String.format(Locale.US, "%.1f", rounded).replace('.', ',')
    }

    fun formatPercent(value: Double): String {
        val rounded = Math.round(value * 10.0) / 10.0
        val raw = if (rounded == rounded.toLong().toDouble()) rounded.toLong().toString()
        else String.format(Locale.US, "%.1f", rounded).replace('.', ',')
        return "$raw%"
    }
}

/** Domain rules for the AI tutor chat (derived from docs/API.md §6). */
object TutorRules {
    fun isFinished(session: TutorSession?): Boolean =
        session != null && session.status != TutorStatus.ACTIVE

    fun canInteract(session: TutorSession?): Boolean =
        session != null && session.status == TutorStatus.ACTIVE

    fun helpLevelLabel(level: Int): String = when (level) {
        0 -> "Без помощи"
        1 -> "Наводящий вопрос"
        2 -> "Подсказка"
        3 -> "Разбор"
        else -> "Уровень $level"
    }

    fun statusBannerTitle(status: TutorStatus): String = when (status) {
        TutorStatus.SOLVED -> "Задача решена!"
        TutorStatus.SOLUTION_SHOWN -> "Разбор открыт"
        else -> ""
    }

    fun statusBannerText(status: TutorStatus): String = when (status) {
        TutorStatus.SOLVED -> "Ты дошёл до верного ответа сам. Прогресс и план уже обновлены."
        TutorStatus.SOLUTION_SHOWN -> "Мы разобрали решение шаг за шагом. Попробуй похожее задание, чтобы закрепить."
        else -> ""
    }

    fun kindLabel(kind: MessageKind): String? = when (kind) {
        MessageKind.HINT -> "Подсказка"
        MessageKind.EXPLANATION -> "Объяснение"
        MessageKind.SOLUTION -> "Разбор"
        else -> null
    }

    /**
     * Кнопка «Подсказка» доступна, пока сервер разрешает шаг помощи:
     * learning — до 3 шагов помощи и пока есть подсказки лестницы; practice — 1 подсказка.
     * После 409/локального лимита кнопка также гаснет.
     */
    fun hintDisabled(session: TutorSession?, hintLimitHit: Boolean): Boolean {
        if (session == null) return true
        if (hintLimitHit) return true
        return !session.canHint || !canInteract(session)
    }

    /** «Объясни» — один раз за задачу (в learning и practice); тоже расходует шаг помощи. */
    @Suppress("UNUSED_PARAMETER")
    fun explainDisabled(session: TutorSession?, explainUsed: Boolean, explainLimitHit: Boolean): Boolean {
        if (session == null) return true
        if (explainLimitHit) return true
        return !session.canExplain || !canInteract(session)
    }

    fun attemptsLeft(session: TutorSession?): Int {
        val s = session ?: return 0
        return (s.attemptsLimit - s.attempts).coerceAtLeast(0)
    }

    fun helpLeft(session: TutorSession?): Int {
        val s = session ?: return 0
        return (s.helpLimit - s.hintsUsed).coerceAtLeast(0)
    }

    fun canRewind(session: TutorSession?): Boolean = session != null && session.canRewind

    fun inputDisabled(session: TutorSession?): Boolean = !canInteract(session)

    fun progressFraction(session: TutorSession?): Float = ((session?.progress ?: 0).coerceIn(0, 100)) / 100f

    fun stepLabel(session: TutorSession?): String = "Шаг ${session?.currentStep ?: 1}"

    fun hintLimitMessage(error: AppError): String = when {
        error is AppError.Api && error.code == "explain_limit_reached" ->
            "Объяснение уже было. Попробуй применить его и записать ответ."
        error is AppError.Api && error.code == "help_limit_reached" ->
            "Шаги помощи закончились. Запиши ответ или открой разбор."
        error is AppError.Api && error.code == "hint_limit_reached" ->
            "Подсказки по шагам закончились. Запиши ответ или открой разбор."
        else -> error.userMessage
    }
}

/** Formats dates from the API (ISO 8601 UTC, `YYYY-MM-DD`) for the Russian UI. */
object DateText {
    private val monthsGenitive = listOf(
        "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
    )
    private val monthsShort = listOf(
        "янв.", "февр.", "мар.", "апр.", "мая", "июня",
        "июля", "авг.", "сент.", "окт.", "нояб.", "дек.",
    )

    fun parseIsoDate(value: String?): LocalDate? {
        if (value.isNullOrBlank()) return null
        return try {
            LocalDate.parse(value.take(10))
        } catch (_: DateTimeParseException) {
            null
        }
    }

    fun toIsoDate(date: LocalDate): String = date.toString()

    fun formatDateRu(date: LocalDate): String =
        "${date.dayOfMonth} ${monthsGenitive[date.monthValue - 1]} ${date.year}"

    fun formatDateShort(date: LocalDate): String =
        "%02d.%02d.%d".format(Locale.US, date.dayOfMonth, date.monthValue, date.year)

    fun formatDayMonthShort(date: LocalDate): String =
        "${date.dayOfMonth} ${monthsShort[date.monthValue - 1]}"

    fun daysUntil(date: LocalDate?, today: LocalDate): Long? =
        date?.let { java.time.temporal.ChronoUnit.DAYS.between(today, it) }

    /** "168 дней", "1 день", "сегодня", "экзамен прошёл". */
    fun daysUntilText(date: LocalDate?, today: LocalDate): String? {
        val days = daysUntil(date, today) ?: return null
        return when {
            days > 0 -> "$days ${ReadinessText.plural(days.toInt(), "день", "дня", "дней")}"
            days == 0L -> "сегодня"
            else -> "экзамен прошёл"
        }
    }

    private fun parseDateTime(iso: String?): java.time.LocalDateTime? {
        if (iso.isNullOrBlank()) return null
        return try {
            OffsetDateTime.parse(iso).atZoneSameInstant(ZoneId.systemDefault()).toLocalDateTime()
        } catch (_: Exception) {
            try {
                Instant.parse(iso).atZone(ZoneId.systemDefault()).toLocalDateTime()
            } catch (_: Exception) {
                try {
                    java.time.LocalDateTime.parse(iso)
                } catch (_: Exception) {
                    null
                }
            }
        }
    }

    /** "23 дек., 14:05" (local time) or an empty string when the value can't be parsed. */
    fun formatDateTime(iso: String?): String {
        val dt = parseDateTime(iso) ?: return ""
        return "${dt.dayOfMonth} ${monthsShort[dt.monthValue - 1]}, %02d:%02d".format(Locale.US, dt.hour, dt.minute)
    }

    fun formatDateFromIso(iso: String?): String =
        parseIsoDate(iso)?.let { formatDateRu(it) } ?: ""
}

/** Small formatting helpers for task metadata. */
object TaskLabels {
    fun difficultyLabel(difficulty: Int): String = when (difficulty) {
        1, 2 -> "Базовая"
        3 -> "Средняя"
        4, 5 -> "Высокая"
        else -> "Сложность $difficulty"
    }

    fun modeLabel(mode: TaskMode): String = when (mode) {
        TaskMode.LEARNING -> "Обучение"
        TaskMode.PRACTICE -> "Практика"
        TaskMode.EXAM -> "Экзамен"
    }

    fun errorTypeLabel(errorType: String?): String? = when (errorType) {
        "concept" -> "Непонимание концепции"
        "calculation" -> "Вычислительная ошибка"
        "formula" -> "Ошибка в формуле"
        "logic" -> "Ошибка в рассуждении"
        "inattention" -> "Невнимательность"
        "incomplete" -> "Незавершённое решение"
        "unknown" -> "Сложно определить причину"
        else -> null
    }

    fun taskTypeHint(task: Task): String = when (task.taskType) {
        TaskType.SINGLE_CHOICE -> "Выбери один вариант ответа"
        TaskType.SHORT_ANSWER -> "Введи краткий ответ"
        TaskType.OPEN_RESPONSE -> "Введи финальный ответ и рассуждение"
        TaskType.UNKNOWN -> "Введи ответ"
    }
}

/** Diagnostic-specific helpers. */
object DiagnosticRules {
    fun isCompleted(status: DiagnosticStatus): Boolean = status == DiagnosticStatus.COMPLETED

    fun timerText(seconds: Int): String {
        val safe = seconds.coerceAtLeast(0)
        return "%02d:%02d".format(Locale.US, safe / 60, safe % 60)
    }

    fun isUrgent(seconds: Int): Boolean = seconds in 0..59

    fun questionCounter(index: Int, total: Int): String = "Вопрос $index из $total"

    fun exitWarning(): String = "Таймер не останавливается. Ты сможешь вернуться к диагностике, пока не вышло время."
}
