package ru.examtutor.feature.history

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.SupportAgent
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtIconButton
import ru.examtutor.core.design.EtDialog
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SectionTitle
import ru.examtutor.core.design.Space
import ru.examtutor.core.math.MathText
import ru.examtutor.domain.model.AiReportCreated
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.CriticalGap
import ru.examtutor.domain.model.DiagnosticAnswerItem
import ru.examtutor.domain.model.DiagnosticText
import ru.examtutor.domain.model.HistoryAttempt
import ru.examtutor.domain.model.HistoryDetail
import ru.examtutor.domain.model.HistoryMessage
import ru.examtutor.domain.model.HistoryType
import ru.examtutor.domain.model.TutorSource
import ru.examtutor.domain.model.Verification
import ru.examtutor.domain.repository.FamilyRepository
import ru.examtutor.domain.repository.HistoryRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.domain.util.TaskLabels
import ru.examtutor.feature.components.AiReportDialog
import ru.examtutor.feature.components.AiReportTarget
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.FullScreenLoading
import ru.examtutor.feature.components.StatusPill
import ru.examtutor.feature.components.StatusTone
import ru.examtutor.feature.components.VerificationBadge
import ru.examtutor.feature.components.VerificationDetails
import ru.examtutor.feature.components.historyTypeIcon
import ru.examtutor.feature.components.historyTypeTone
import ru.examtutor.feature.components.humanDuration
import javax.inject.Inject

data class HistoryDetailUiState(
    val loading: Boolean = true,
    val error: AppError? = null,
    val detail: HistoryDetail? = null,
    val isParent: Boolean = false,
    val reported: Map<String, String> = emptyMap(),
    val deleting: Boolean = false,
    val deleted: Boolean = false,
    val deleteError: String? = null,
)

@HiltViewModel
class HistoryDetailViewModel @Inject constructor(
    private val historyRepository: HistoryRepository,
    private val familyRepository: FamilyRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    private val type: HistoryType = HistoryType.fromApi(savedStateHandle.get<String>("type")) ?: HistoryType.TUTOR_SESSION
    private val id: String = savedStateHandle.get<String>("id").orEmpty()
    private val studentId: String? = savedStateHandle.get<String>("studentId")?.takeIf { it.isNotBlank() }

    private val _state = MutableStateFlow(HistoryDetailUiState(isParent = studentId != null))
    val state: StateFlow<HistoryDetailUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            val result = if (studentId != null) {
                familyRepository.childHistoryDetail(studentId, type, id)
            } else {
                historyRepository.detail(type, id)
            }
            when (result) {
                is AppResult.Success -> _state.update { it.copy(loading = false, detail = result.data, error = null) }
                is AppResult.Failure -> _state.update { it.copy(loading = false, error = result.error) }
            }
        }
    }

    fun markReported(messageId: String, ticketNumber: String) {
        _state.update { it.copy(reported = it.reported + (messageId to ticketNumber)) }
    }

    /** Удаление диалога тьютора доступно только ученику-владельцу, не родителю. */
    fun deleteTutorSession() {
        val current = _state.value
        if (studentId != null || type != HistoryType.TUTOR_SESSION || current.deleting || current.deleted) return
        _state.update { it.copy(deleting = true, deleteError = null) }
        viewModelScope.launch {
            when (val result = historyRepository.deleteTutorSession(id)) {
                is AppResult.Success -> _state.update { it.copy(deleting = false, deleted = true) }
                is AppResult.Failure -> _state.update {
                    it.copy(deleting = false, deleteError = result.error.userMessage)
                }
            }
        }
    }

    fun clearDeleteError() {
        _state.update { it.copy(deleteError = null) }
    }

    /** AI reports are only allowed for the student's own tutor message; parents are routed to support. */
    suspend fun reportAiError(messageId: String, description: String): AppResult<AiReportCreated> {
        if (studentId != null) {
            return AppResult.Failure(AppError.Api(code = "permission_denied", httpStatus = 403))
        }
        val sessionId = _state.value.detail?.reportSessionId
            ?: return AppResult.Failure(AppError.Unexpected("sessionId"))
        return historyRepository.reportAiError(sessionId, messageId, description)
    }
}

@Composable
fun HistoryDetailScreen(
    onBack: () -> Unit,
    onReportViaSupport: ((taskId: String?, sessionId: String?) -> Unit)? = null,
) {
    val vm: HistoryDetailViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    val detail = state.detail
    var reportTarget by remember { mutableStateOf<AiReportTarget?>(null) }
    var confirmDelete by remember { mutableStateOf(false) }
    val canDelete = detail?.type == HistoryType.TUTOR_SESSION && !state.isParent

    LaunchedEffect(state.deleted) {
        if (state.deleted) onBack()
    }

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        EtTopBar(
            title = "Запись истории",
            subtitle = detail?.let { it.type.label + (if (state.isParent) " · история ребёнка" else "") },
            onBack = onBack,
            actions = {
                if (canDelete) {
                    EtIconButton(
                        icon = Icons.Rounded.DeleteOutline,
                        contentDescription = "Удалить диалог",
                        onClick = { confirmDelete = true },
                        enabled = !state.deleting && !state.loading,
                    )
                }
                EtIconButton(
                    icon = Icons.Rounded.Refresh,
                    contentDescription = "Обновить запись",
                    onClick = vm::load,
                    enabled = !state.loading,
                )
            },
        )
        if (state.deleteError != null) {
            NoticeBanner(
                text = state.deleteError!!,
                tone = NoticeTone.WARNING,
                actionLabel = "Скрыть",
                onAction = vm::clearDeleteError,
                modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x2),
            )
        }
        when {
            state.loading && detail == null -> FullScreenLoading(label = "Загружаем запись…")
            state.error != null && detail == null -> {
                val permissionDenied = (state.error as? AppError.Api)?.code == "permission_denied" ||
                    (state.error as? AppError.Api)?.httpStatus == 403
                val historyExpired = (state.error as? AppError.Api)?.code == "history_expired" ||
                    (state.error as? AppError.Api)?.code == "upgrade_required"
                AppErrorView(
                    error = state.error!!,
                    onRetry = vm::load,
                    title = when {
                        permissionDenied && state.isParent -> "История ребёнка закрыта"
                        permissionDenied -> "Доступ к истории закрыт"
                        historyExpired -> "Запись недоступна"
                        else -> "Не удалось загрузить запись"
                    },
                    secondaryLabel = if (permissionDenied) null else "Назад",
                    onSecondary = if (permissionDenied) null else onBack,
                    modifier = Modifier.fillMaxSize(),
                )
            }
            detail != null -> HistoryDetailContent(
                detail = detail,
                state = state,
                onReportViaSupport = onReportViaSupport,
                onReport = { message, d ->
                    reportTarget = AiReportTarget(
                        sessionId = d.reportSessionId.orEmpty(),
                        taskId = d.taskId,
                        messageId = message.id,
                        messageText = message.content,
                        sources = message.sources.ifEmpty { d.sources },
                        model = message.model ?: d.model,
                        promptVersion = message.promptVersion ?: d.promptVersion,
                        provider = message.provider ?: d.provider,
                        messageCreatedAt = message.createdAt,
                    )
                },
            )
        }
    }

    val target = reportTarget
    if (target != null) {
        AiReportDialog(
            target = target,
            onDismiss = { reportTarget = null },
            onSubmit = { description -> vm.reportAiError(target.messageId, description) },
            onReported = { messageId, ticketNumber -> vm.markReported(messageId, ticketNumber) },
        )
    }
    if (confirmDelete) {
        EtDialog(
            title = "Удалить диалог?",
            message = "Сообщения этого диалога будут удалены безвозвратно. Учебные попытки останутся в прогрессе и истории занятий.",
            confirmLabel = "Удалить",
            onConfirm = {
                confirmDelete = false
                vm.deleteTutorSession()
            },
            onDismiss = { confirmDelete = false },
            dismissLabel = "Отмена",
            destructive = true,
            loading = state.deleting,
        )
    }
}

@Composable
private fun HistoryDetailContent(
    detail: HistoryDetail,
    state: HistoryDetailUiState,
    onReportViaSupport: ((taskId: String?, sessionId: String?) -> Unit)?,
    onReport: (HistoryMessage, HistoryDetail) -> Unit,
) {
    val colors = ExamTheme.colors
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x3, bottom = Space.x8),
        verticalArrangement = Arrangement.spacedBy(Space.x3),
    ) {
        item(key = "header") {
            DetailHeader(detail)
        }
        if (state.isParent && detail.type == HistoryType.TUTOR_SESSION) {
            item(key = "parent-note") {
                NoticeBanner(
                    text = "Ты смотришь историю ребёнка. Сообщить об ошибке в ответе ИИ можно через обращение в поддержку — выбери тему «Ошибка в ответе ИИ».",
                    tone = NoticeTone.INFO,
                    actionLabel = if (onReportViaSupport != null) "В поддержку" else null,
                    onAction = if (onReportViaSupport != null) {
                        { onReportViaSupport(detail.taskId, detail.reportSessionId) }
                    } else null,
                )
            }
        }
        if (state.error != null) {
            item(key = "inline-error") {
                NoticeBanner(
                    text = state.error!!.userMessage,
                    tone = NoticeTone.ERROR,
                )
            }
        }
        when (detail.type) {
            HistoryType.TUTOR_SESSION -> tutorDetailItems(
                detail = detail,
                state = state,
                onReport = onReport,
                onReportViaSupport = onReportViaSupport,
            )
            HistoryType.TASK_ATTEMPT -> attemptDetailItems(detail)
            HistoryType.DIAGNOSTIC -> diagnosticDetailItems(detail)
        }
        if (detail.verification != null && detail.type != HistoryType.DIAGNOSTIC) {
            item(key = "verification-top") {
                Column {
                    SectionTitle(title = "Проверка ответа", overline = "VERIFICATION")
                    Spacer(Modifier.height(8.dp))
                    VerificationDetails(verification = detail.verification, showReferenceAnswer = true)
                }
            }
        }
        if (detail.sources.isNotEmpty() && detail.messages.none { it.sources.isNotEmpty() } && detail.type != HistoryType.TUTOR_SESSION) {
            item(key = "sources") {
                Column {
                    SectionTitle(title = "Источники", overline = "ИСТОЧНИКИ")
                    Spacer(Modifier.height(4.dp))
                    SourceList(detail.sources)
                }
            }
        }
        if (detail.taskId != null && detail.type != HistoryType.DIAGNOSTIC) {
            item(key = "ids") {
                Text(
                    text = "ID задания: ${detail.taskId}" + (detail.reportSessionId?.let { " · ID сессии: $it" } ?: ""),
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.muted,
                )
            }
        }
    }
}

@Composable
private fun DetailHeader(detail: HistoryDetail) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusPill(
                text = detail.type.label,
                tone = historyTypeTone(detail.type),
                icon = historyTypeIcon(detail.type),
            )
            Spacer(Modifier.weight(1f))
            val whenText = DateText.formatDateTime(detail.createdAt ?: detail.lastActivityAt).ifBlank {
                DateText.formatDateFromIso(detail.createdAt)
            }
            if (whenText.isNotBlank()) {
                Text(text = whenText, style = MaterialTheme.typography.labelMedium, color = colors.muted)
            }
        }
        Spacer(Modifier.height(10.dp))
        MathText(
            text = detail.title,
            style = MaterialTheme.typography.titleLarge,
            color = colors.onSurface,
        )
        if (detail.taskTopic.isNotBlank() && detail.taskTopic != detail.title) {
            Spacer(Modifier.height(4.dp))
            Text(
                text = detail.taskTopic,
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
        }
        Spacer(Modifier.height(10.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            val resultLabel = detail.resultLabel
            if (resultLabel.isNotBlank()) {
                val tone = when {
                    detail.isCorrect == true -> StatusTone.SUCCESS
                    detail.isCorrect == false -> StatusTone.ERROR
                    detail.result == "solved" || detail.result == "completed" || detail.result == "correct" -> StatusTone.SUCCESS
                    detail.result == "incorrect" || detail.result == "abandoned" -> StatusTone.WARNING
                    detail.result == "solution_shown" || detail.result == "partial" -> StatusTone.ACCENT
                    else -> StatusTone.NEUTRAL
                }
                StatusPill(text = resultLabel, tone = tone)
            }
            if (detail.type == HistoryType.TUTOR_SESSION) {
                val hintCount = detail.hintsUsed
                if (hintCount > 0) StatusPill(text = "Подсказок: $hintCount")
                val attempts = detail.attemptsCount
                if (attempts > 0) StatusPill(text = "Попыток: $attempts")
            }
            if (detail.type == HistoryType.DIAGNOSTIC) {
                if (detail.readinessPercent != null) StatusPill(text = "Готовность ${detail.readinessPercent}%", tone = StatusTone.INFO)
            }
            val duration = humanDuration(detail.durationMs)
            if (duration.isNotBlank()) StatusPill(text = duration)
        }
        if (detail.mode != null || detail.provider != null || detail.model != null || detail.promptVersion != null) {
            Spacer(Modifier.height(10.dp))
            HorizontalDivider(thickness = 1.dp, color = colors.outlineVariant)
            Spacer(Modifier.height(8.dp))
            detail.mode?.takeIf { it.isNotBlank() }?.let { MetaLine("Режим", modeLabel(it)) }
            detail.provider?.takeIf { it.isNotBlank() }?.let { MetaLine("Провайдер", it) }
            detail.model?.takeIf { it.isNotBlank() }?.let { MetaLine("Модель", it) }
            detail.promptVersion?.takeIf { it.isNotBlank() }?.let { MetaLine("Версия промпта", it) }
        }
    }
}

@Composable
private fun MetaLine(label: String, value: String) {
    val colors = ExamTheme.colors
    Row(modifier = Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
        Text(text = label, style = MaterialTheme.typography.bodySmall, color = colors.muted, modifier = Modifier.width(118.dp))
        Text(text = value, style = MaterialTheme.typography.bodySmall, color = colors.onSurface, modifier = Modifier.weight(1f))
    }
}

private fun modeLabel(mode: String): String = when (mode) {
    "learning" -> "Обучение"
    "practice" -> "Практика"
    "exam" -> "Экзамен"
    else -> mode
}

private sealed interface TimelineEntry {
    val createdAt: String?
    val key: String

    data class MessageEntry(val message: HistoryMessage) : TimelineEntry {
        override val createdAt: String? get() = message.createdAt
        override val key: String get() = "m:" + message.id.ifBlank { message.hashCode().toString() }
    }

    data class AttemptEntry(val attempt: HistoryAttempt) : TimelineEntry {
        override val createdAt: String? get() = attempt.createdAt
        override val key: String get() = "a:" + attempt.id.ifBlank { attempt.hashCode().toString() }
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.tutorDetailItems(
    detail: HistoryDetail,
    state: HistoryDetailUiState,
    onReport: (HistoryMessage, HistoryDetail) -> Unit,
    onReportViaSupport: ((taskId: String?, sessionId: String?) -> Unit)?,
) {
    val timeline = (detail.messages.map { TimelineEntry.MessageEntry(it) } + detail.attempts.map { TimelineEntry.AttemptEntry(it) })
        .sortedBy { it.createdAt ?: "" }
    item(key = "tutor-intro") {
        if (detail.messages.isEmpty() && detail.attempts.isEmpty()) {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    text = "В этой сессии пока нет сообщений. Возможно, она была только создана.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = ExamTheme.colors.onSurfaceVariant,
                )
            }
        } else {
            SectionTitle(
                title = "Хронология занятия",
                overline = "ДИАЛОГ, ПОДСКАЗКИ И ПОПЫТКИ",
                trailing = { StatusPill(text = "Записей: ${timeline.size}") },
            )
        }
    }
    items(timeline.size, key = { timeline[it].key }) { index ->
        when (val entry = timeline[index]) {
            is TimelineEntry.MessageEntry -> MessageCard(
                message = entry.message,
                detail = detail,
                isParent = state.isParent,
                reportedTicket = state.reported[entry.message.id],
                onReport = { onReport(entry.message, detail) },
            )
            is TimelineEntry.AttemptEntry -> AttemptCard(attempt = entry.attempt)
        }
    }
    if (detail.hints.isNotEmpty()) {
        item(key = "hint-ladder") {
            Column {
                SectionTitle(title = "Лестница подсказок", overline = "ПОДСКАЗКИ")
                Spacer(Modifier.height(6.dp))
                ExamCard(modifier = Modifier.fillMaxWidth()) {
                    detail.hints.forEachIndexed { index, hint ->
                        if (index > 0) {
                            Spacer(Modifier.height(10.dp))
                            HorizontalDivider(thickness = 1.dp, color = ExamTheme.colors.outlineVariant)
                            Spacer(Modifier.height(10.dp))
                        }
                        Text(
                            text = "Подсказка ${index + 1}",
                            style = MaterialTheme.typography.labelSmall,
                            color = ExamTheme.colors.muted,
                        )
                        Spacer(Modifier.height(2.dp))
                        MathText(text = hint, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                    }
                }
            }
        }
    }
    if (!detail.solution.isNullOrBlank() || !detail.conceptExplanation.isNullOrBlank()) {
        item(key = "solution") {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                if (!detail.conceptExplanation.isNullOrBlank()) {
                    Text(text = "КОНЦЕПЦИЯ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                    Spacer(Modifier.height(4.dp))
                    MathText(text = detail.conceptExplanation!!, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                    if (!detail.solution.isNullOrBlank()) Spacer(Modifier.height(12.dp))
                }
                if (!detail.solution.isNullOrBlank()) {
                    Text(text = "ПРОВЕРЕННОЕ РЕШЕНИЕ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                    Spacer(Modifier.height(4.dp))
                    MathText(text = detail.solution!!, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                }
            }
        }
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.attemptDetailItems(detail: HistoryDetail) {
    item(key = "attempt-card") {
        ExamCard(
            modifier = Modifier.fillMaxWidth(),
            borderColor = when (detail.isCorrect) {
                true -> ExamTheme.colors.success
                false -> ExamTheme.colors.error
                null -> ExamTheme.colors.outlineVariant
            },
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = if (detail.isCorrect == true) Icons.Rounded.CheckCircle else Icons.Rounded.ErrorOutline,
                    contentDescription = null,
                    tint = when (detail.isCorrect) {
                        true -> ExamTheme.colors.success
                        false -> ExamTheme.colors.error
                        null -> ExamTheme.colors.muted
                    },
                    modifier = Modifier.size(24.dp),
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = when (detail.isCorrect) {
                        true -> "Ответ верный"
                        false -> "Ответ неверный"
                        null -> "Результат попытки"
                    },
                    style = MaterialTheme.typography.titleMedium,
                    color = ExamTheme.colors.onSurface,
                )
            }
            if (!detail.answer.isNullOrBlank()) {
                Spacer(Modifier.height(10.dp))
                Text(text = "ТВОЙ ОТВЕТ" + if (detail.normalizedAnswer != null && detail.normalizedAnswer != detail.answer) " · ${detail.normalizedAnswer}" else "", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                Spacer(Modifier.height(3.dp))
                MathText(text = detail.answer!!, style = MaterialTheme.typography.bodyLarge, color = ExamTheme.colors.onSurface)
            }
            if (!detail.reasoning.isNullOrBlank()) {
                Spacer(Modifier.height(10.dp))
                Text(text = "РЕШЕНИЕ И РАССУЖДЕНИЕ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                Spacer(Modifier.height(3.dp))
                MathText(text = detail.reasoning!!, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
            }
            val correct = detail.correctAnswer ?: detail.referenceAnswer
            if (!correct.isNullOrBlank()) {
                Spacer(Modifier.height(10.dp))
                NoticeBanner(text = "Правильный ответ: $correct", tone = NoticeTone.INFO)
            }
            if (!detail.feedback.isNullOrBlank()) {
                Spacer(Modifier.height(10.dp))
                Text(text = "КОММЕНТАРИЙ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                Spacer(Modifier.height(3.dp))
                MathText(text = detail.feedback!!, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
            }
            if (!detail.errorType.isNullOrBlank()) {
                Spacer(Modifier.height(6.dp))
                StatusPill(text = TaskLabels.errorTypeLabel(detail.errorType) ?: detail.errorType!!, tone = StatusTone.WARNING)
            }
            if (detail.verification != null) {
                Spacer(Modifier.height(10.dp))
                VerificationDetails(verification = detail.verification, showReferenceAnswer = false)
            }
        }
    }
    if (!detail.hintLadder.isEmpty()) {
        item(key = "hints") {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Text(text = "ПОДСКАЗКИ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                detail.hintLadder.forEachIndexed { index, hint ->
                    Spacer(Modifier.height(6.dp))
                    MathText(text = "${index + 1}. $hint", style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                }
            }
        }
    }
    if (!detail.conceptExplanation.isNullOrBlank() || !detail.solution.isNullOrBlank()) {
        item(key = "solution") {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                if (!detail.conceptExplanation.isNullOrBlank()) {
                    Text(text = "КОНЦЕПЦИЯ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                    Spacer(Modifier.height(4.dp))
                    MathText(text = detail.conceptExplanation!!, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                    if (!detail.solution.isNullOrBlank()) Spacer(Modifier.height(12.dp))
                }
                if (!detail.solution.isNullOrBlank()) {
                    Text(text = "РАЗБОР", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                    Spacer(Modifier.height(4.dp))
                    MathText(text = detail.solution!!, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                }
            }
        }
    }
    if (detail.sources.isNotEmpty()) {
        item(key = "sources") {
            Column {
                SectionTitle(title = "Источники", overline = "ИСТОЧНИКИ")
                Spacer(Modifier.height(4.dp))
                SourceList(detail.sources)
            }
        }
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.diagnosticDetailItems(detail: HistoryDetail) {
    item(key = "diag-summary") {
        ExamCard(modifier = Modifier.fillMaxWidth()) {
            if (detail.overallLevel != null) {
                Text(
                    text = "УРОВЕНЬ ПО ИТОГАМ",
                    style = MaterialTheme.typography.labelSmall,
                    color = ExamTheme.colors.muted,
                )
                Spacer(Modifier.height(2.dp))
                Text(
                    text = DiagnosticText.overallLevel(detail.overallLevel),
                    style = MaterialTheme.typography.titleLarge,
                    color = ExamTheme.colors.onSurface,
                )
                Spacer(Modifier.height(8.dp))
            }
            if (!detail.summary.isNullOrBlank()) {
                Text(text = detail.summary, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                Spacer(Modifier.height(8.dp))
            }
            detail.stopReason?.let { reason ->
                DiagnosticText.stopReason(reason)?.let {
                    NoticeBanner(text = it, tone = NoticeTone.INFO)
                    Spacer(Modifier.height(8.dp))
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (detail.readinessPercent != null) StatusPill(text = "Готовность ${detail.readinessPercent}%", tone = StatusTone.INFO)
                if (detail.totalQuestions > 0) StatusPill(text = "Вопросов: ${detail.totalQuestions}")
                if (detail.correctCount > 0 || detail.answeredCount > 0) StatusPill(text = "Верно: ${detail.correctCount} из ${detail.answeredCount}")
                detail.confidence?.let { conf ->
                    DiagnosticText.confidenceLabel(conf)?.let { StatusPill(text = "Уверенность: $it") }
                }
            }
            if (detail.readinessPercent == null && detail.overallLevel == null && detail.summary.isNullOrBlank()) {
                Text(
                    text = "Диагностика ещё не завершена — итоговый результат появится после последнего ответа.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = ExamTheme.colors.onSurfaceVariant,
                )
            }
        }
    }
    if (detail.criticalGaps.isNotEmpty()) {
        item(key = "diag-gaps-title") {
            SectionTitle(title = "Критические пробелы", overline = "ЧТО ЗАКРЫТЬ В ПЕРВУЮ ОЧЕРЕДЬ")
        }
        items(detail.criticalGaps.size, key = { "gap:" + detail.criticalGaps[it].skillId + ":" + detail.criticalGaps[it].title }) { index ->
            CriticalGapCard(detail.criticalGaps[index])
        }
    }
    if (detail.diagnostic?.recommendedTopicOrder?.isNotEmpty() == true) {
        item(key = "diag-order") {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Text(text = "РЕКОМЕНДУЕМЫЙ ПОРЯДОК ТЕМ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                detail.diagnostic!!.recommendedTopicOrder.forEachIndexed { index, topic ->
                    Spacer(Modifier.height(8.dp))
                    Row(verticalAlignment = Alignment.Top) {
                        Text(
                            text = "${index + 1}.",
                            style = MaterialTheme.typography.labelLarge,
                            color = ExamTheme.colors.primary,
                            modifier = Modifier.width(22.dp),
                        )
                        Column(Modifier.weight(1f)) {
                            Text(text = topic.title, style = MaterialTheme.typography.bodyLarge, color = ExamTheme.colors.onSurface)
                            val meta = buildString {
                                append("освоено ${topic.masteryPercent}%")
                                if (topic.estimatedMinutes > 0) append(" · ~${topic.estimatedMinutes} мин")
                            }
                            Text(text = meta, style = MaterialTheme.typography.bodySmall, color = ExamTheme.colors.muted)
                        }
                    }
                }
                detail.diagnostic?.recommendedSessionsPerWeek?.let { sessions ->
                    Spacer(Modifier.height(10.dp))
                    NoticeBanner(
                        text = "Рекомендуемый темп: $sessions ${sessionsWord(sessions)} в неделю.",
                        tone = NoticeTone.INFO,
                    )
                }
            }
        }
    }
    if (detail.diagnosticAnswers.isNotEmpty()) {
        item(key = "diag-answers-title") {
            SectionTitle(title = "Ответы на вопросы", overline = "РАЗБОР ДИАГНОСТИКИ")
        }
        items(detail.diagnosticAnswers.size, key = { "ans:" + detail.diagnosticAnswers[it].id.ifBlank { it.toString() } }) { index ->
            DiagnosticAnswerCard(index + 1, detail.diagnosticAnswers[index])
        }
    }
    if (detail.diagnostic != null) {
        val gaps = detail.diagnostic!!.criticalGaps
        if (gaps.isNotEmpty() && detail.criticalGaps.isEmpty()) {
            item(key = "diag-gaps-title-2") {
                SectionTitle(title = "Критические пробелы", overline = "ЧТО ЗАКРЫТЬ В ПЕРВУЮ ОЧЕРЕДЬ")
            }
            items(gaps.size, key = { "gap2:" + gaps[it].skillId + ":" + gaps[it].title }) { index ->
                CriticalGapCard(gaps[index])
            }
        }
    }
}

private fun sessionsWord(n: Int): String = when {
    n % 10 == 1 && n % 100 != 11 -> "занятие"
    n % 10 in 2..4 && n % 100 !in 12..14 -> "занятия"
    else -> "занятий"
}

@Composable
private fun CriticalGapCard(gap: CriticalGap) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth(), borderColor = colors.outlineVariant) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = gap.title,
                style = MaterialTheme.typography.titleMedium,
                color = colors.onSurface,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(8.dp))
            StatusPill(text = "Освоено ${(gap.mastery * 100).toInt()}%", tone = StatusTone.ACCENT)
        }
        if (gap.topicTitle.isNotBlank()) {
            Spacer(Modifier.height(2.dp))
            Text(text = "Тема: ${gap.topicTitle}", style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
        }
        Spacer(Modifier.height(6.dp))
        Text(
            text = DiagnosticText.gapRecommendation(gap),
            style = MaterialTheme.typography.bodyMedium,
            color = colors.onSurfaceVariant,
        )
    }
}

@Composable
private fun DiagnosticAnswerCard(position: Int, answer: DiagnosticAnswerItem) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = "Вопрос $position",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
                modifier = Modifier.weight(1f),
            )
            StatusPill(
                text = when (answer.isCorrect) {
                    true -> "Верно"
                    false -> "Неверно"
                    null -> "Без оценки"
                },
                tone = when (answer.isCorrect) {
                    true -> StatusTone.SUCCESS
                    false -> StatusTone.ERROR
                    null -> StatusTone.NEUTRAL
                },
            )
        }
        if (answer.topicTitle.isNotBlank()) {
            Spacer(Modifier.height(4.dp))
            Text(text = answer.topicTitle, style = MaterialTheme.typography.labelLarge, color = colors.onSurfaceVariant)
        }
        if (answer.taskStatement.isNotBlank()) {
            Spacer(Modifier.height(6.dp))
            MathText(text = answer.taskStatement, style = MaterialTheme.typography.bodyMedium, color = colors.onSurface)
        }
        Spacer(Modifier.height(8.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            AnswerValue("Твой ответ", answer.userAnswer.ifBlank { "—" }, colors.onSurface)
            if (answer.correctAnswer.isNotBlank()) {
                AnswerValue("Верный ответ", answer.correctAnswer, colors.success)
            }
        }
        if (answer.errorType != null) {
            Spacer(Modifier.height(6.dp))
            Text(
                text = TaskLabels.errorTypeLabel(answer.errorType) ?: answer.errorType!!,
                style = MaterialTheme.typography.bodySmall,
                color = colors.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun androidx.compose.foundation.layout.RowScope.AnswerValue(label: String, value: String, color: Color) {
    Column(modifier = Modifier.weight(1f)) {
        Text(text = label.uppercase(), style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
        Spacer(Modifier.height(2.dp))
        Text(text = value, style = MaterialTheme.typography.bodyLarge, color = color)
    }
}

@Composable
private fun MessageCard(
    message: HistoryMessage,
    detail: HistoryDetail,
    isParent: Boolean,
    reportedTicket: String?,
    onReport: () -> Unit,
) {
    val colors = ExamTheme.colors
    val isUser = message.isUser
    val label = when {
        isUser -> "Ты"
        message.kind == "hint" -> "Тьютор · подсказка"
        message.kind == "explanation" -> "Тьютор · объяснение"
        message.kind == "solution" -> "Тьютор · разбор"
        message.kind == "welcome" -> "Тьютор · приветствие"
        else -> "Тьютор"
    }
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = if (isUser) colors.primaryContainer else colors.surface,
        border = BorderStroke(1.dp, if (isUser) colors.primaryContainer else colors.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = label.uppercase(),
                    style = MaterialTheme.typography.labelSmall,
                    color = if (isUser) colors.onPrimaryContainer else colors.muted,
                    modifier = Modifier.weight(1f),
                )
                val whenText = DateText.formatDateTime(message.createdAt)
                if (whenText.isNotBlank()) {
                    Text(text = whenText, style = MaterialTheme.typography.labelSmall, color = colors.muted)
                }
            }
            Spacer(Modifier.height(6.dp))
            MathText(
                text = message.content,
                style = MaterialTheme.typography.bodyLarge,
                color = if (isUser) colors.onPrimaryContainer else colors.onSurface,
            )
            if (!message.hint.isNullOrBlank() && message.hint != message.content) {
                Spacer(Modifier.height(8.dp))
                AnswerBlock("ПОДСКАЗКА", message.hint!!, colors.secondary)
            }
            if (!message.explanation.isNullOrBlank() && message.explanation != message.content) {
                Spacer(Modifier.height(8.dp))
                AnswerBlock("ОБЪЯСНЕНИЕ", message.explanation!!, colors.primary)
            }
            if (!message.nextQuestion.isNullOrBlank()) {
                Spacer(Modifier.height(8.dp))
                AnswerBlock("СЛЕДУЮЩИЙ ВОПРОС", message.nextQuestion!!, colors.onSurface)
            }
            message.evaluation?.let { evaluation ->
                Spacer(Modifier.height(8.dp))
                val correct = evaluation.isCorrect == true
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = if (correct) Icons.Rounded.CheckCircle else Icons.Rounded.ErrorOutline,
                        contentDescription = null,
                        tint = if (correct) colors.success else colors.warning,
                        modifier = Modifier.size(16.dp),
                    )
                    Spacer(Modifier.width(5.dp))
                    Text(
                        text = if (correct) "Ответ засчитан" else "Пока неверно — разбираемся дальше",
                        style = MaterialTheme.typography.labelMedium,
                        color = if (correct) colors.success else colors.warning,
                    )
                }
                evaluation.feedback?.takeIf { it.isNotBlank() }?.let {
                    Spacer(Modifier.height(4.dp))
                    Text(text = it, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                }
            }
            val sources = message.sources.distinctBy { it.documentTitle ?: it.url ?: it.title }
                .ifEmpty { if (message.isAssistant) detail.sources else emptyList() }
                .take(5)
            if (!isUser && sources.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                HorizontalDivider(thickness = 1.dp, color = colors.outlineVariant)
                Spacer(Modifier.height(6.dp))
                Text(text = "ИСТОЧНИКИ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                SourceList(sources)
            }
            if (!message.isUser && message.verification != null) {
                Spacer(Modifier.height(8.dp))
                VerificationDetails(verification = message.verification, showReferenceAnswer = false)
            }
            if (!message.isUser) {
                val meta = buildList {
                    (message.model ?: detail.model)?.takeIf { it.isNotBlank() }?.let { add("модель: $it") }
                    (message.promptVersion ?: detail.promptVersion)?.takeIf { it.isNotBlank() }?.let { add("промпт: $it") }
                    (message.provider ?: detail.provider)?.takeIf { it.isNotBlank() }?.let { add("провайдер: $it") }
                    message.responseTimeMs?.takeIf { it > 0 }?.let { add("ответ за ${it} мс") }
                }
                if (meta.isNotEmpty()) {
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = meta.joinToString(" · "),
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                }
                if (!isParent && message.id.isNotBlank()) {
                    Spacer(Modifier.height(2.dp))
                    EtTextButton(
                        text = if (reportedTicket != null) {
                            "Жалоба отправлена" + if (reportedTicket.isNotBlank()) " · $reportedTicket" else ""
                        } else {
                            "Сообщить об ошибке"
                        },
                        onClick = onReport,
                        enabled = reportedTicket == null,
                        icon = Icons.Rounded.Flag,
                    )
                }
            }
        }
    }
}

@Composable
private fun AnswerBlock(label: String, text: String, accent: Color) {
    val colors = ExamTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        color = colors.surfaceVariant,
    ) {
        Column(modifier = Modifier.padding(10.dp)) {
            Text(text = label, style = MaterialTheme.typography.labelSmall, color = accent)
            Spacer(Modifier.height(2.dp))
            MathText(text = text, style = MaterialTheme.typography.bodyMedium, color = colors.onSurface)
        }
    }
}

@Composable
private fun AttemptCard(attempt: HistoryAttempt) {
    val colors = ExamTheme.colors
    ExamCard(
        modifier = Modifier.fillMaxWidth(),
        borderColor = when (attempt.isCorrect) {
            true -> colors.success
            false -> colors.error
            null -> colors.outlineVariant
        },
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusPill(
                text = "Попытка",
                tone = StatusTone.NEUTRAL,
            )
            Spacer(Modifier.width(6.dp))
            StatusPill(
                text = when (attempt.isCorrect) {
                    true -> "Верно"
                    false -> "Неверно"
                    null -> "Без оценки"
                },
                tone = when (attempt.isCorrect) {
                    true -> StatusTone.SUCCESS
                    false -> StatusTone.ERROR
                    null -> StatusTone.NEUTRAL
                },
            )
            Spacer(Modifier.weight(1f))
            DateText.formatDateTime(attempt.createdAt).takeIf { it.isNotBlank() }?.let {
                Text(text = it, style = MaterialTheme.typography.labelSmall, color = colors.muted)
            }
        }
        Spacer(Modifier.height(8.dp))
        Text(text = "ОТВЕТ УЧЕНИКА", style = MaterialTheme.typography.labelSmall, color = colors.muted)
        Spacer(Modifier.height(2.dp))
        MathText(
            text = attempt.answer.ifBlank { "—" },
            style = MaterialTheme.typography.bodyLarge,
            color = colors.onSurface,
        )
        if (attempt.feedback.isNotBlank()) {
            Spacer(Modifier.height(6.dp))
            Text(text = attempt.feedback, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
        }
        if (!attempt.errorType.isNullOrBlank()) {
            Spacer(Modifier.height(6.dp))
            StatusPill(
                text = TaskLabels.errorTypeLabel(attempt.errorType) ?: attempt.errorType!!,
                tone = StatusTone.WARNING,
            )
        }
        if (attempt.verification != null) {
            Spacer(Modifier.height(8.dp))
            VerificationDetails(verification = attempt.verification)
        }
    }
}

@Composable
fun SourceList(sources: List<TutorSource>, modifier: Modifier = Modifier) {
    val colors = ExamTheme.colors
    val uriHandler = LocalUriHandler.current
    Column(modifier = modifier.fillMaxWidth()) {
        sources.distinctBy { it.documentTitle ?: it.url ?: it.title }.forEach { source ->
            val url = source.url
            val clickable = url != null && url.startsWith("https://")
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .then(if (clickable) Modifier.clickable { runCatching { uriHandler.openUri(url!!) } } else Modifier)
                    .padding(vertical = 5.dp),
                verticalAlignment = Alignment.Top,
            ) {
                Icon(
                    imageVector = Icons.Rounded.Link,
                    contentDescription = null,
                    tint = if (clickable) colors.primary else colors.muted,
                    modifier = Modifier.size(16.dp),
                )
                Spacer(Modifier.width(6.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        text = source.documentTitle ?: source.title,
                        style = MaterialTheme.typography.labelMedium,
                        color = if (clickable) colors.primary else colors.onSurfaceVariant,
                        maxLines = 3,
                        overflow = TextOverflow.Ellipsis,
                    )
                    if (source.excerpt.isNotBlank()) {
                        Text(
                            text = source.excerpt,
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }
    }
}
