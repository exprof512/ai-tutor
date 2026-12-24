package ru.examtutor.feature.tutor

import android.os.SystemClock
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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Undo
import androidx.compose.material3.CircularProgressIndicator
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
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtDialog
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.Radii
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.core.math.MathText
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.AiReportCreated
import ru.examtutor.domain.model.MessageKind
import ru.examtutor.domain.model.MessageRole
import ru.examtutor.domain.model.QuotaInfo
import ru.examtutor.domain.model.TutorAction
import ru.examtutor.domain.model.TutorMessage
import ru.examtutor.domain.model.TutorMode
import ru.examtutor.domain.model.TutorSession
import ru.examtutor.domain.model.TutorSource
import ru.examtutor.domain.model.TutorStatus
import ru.examtutor.domain.repository.TutorRepository
import ru.examtutor.domain.repository.HistoryRepository
import ru.examtutor.domain.util.TutorRules
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.FullScreenLoading
import ru.examtutor.feature.components.AiReportDialog
import ru.examtutor.feature.components.AiReportTarget
import ru.examtutor.feature.components.QuotaInfoBanner
import ru.examtutor.feature.components.VerificationDetails
import javax.inject.Inject

data class TutorUiState(
    val loading: Boolean = true,
    val session: TutorSession? = null,
    val error: AppError? = null,
    val input: String = "",
    val busy: Boolean = false,
    val busyAction: String? = null,
    val actionError: String? = null,
    val hintLimitHit: Boolean = false,
    val explainLimitHit: Boolean = false,
    val actionQuota: QuotaInfo? = null,
    val reported: Map<String, String> = emptyMap(),
)

@HiltViewModel
class TutorViewModel @Inject constructor(
    private val repository: TutorRepository,
    private val historyRepository: HistoryRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    private val sessionId: String = savedStateHandle.get<String>("sessionId").orEmpty()
    private var turnStartedAt: Long = SystemClock.elapsedRealtime()
    private val _state = MutableStateFlow(TutorUiState())
    val state: StateFlow<TutorUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        if (sessionId.isBlank()) {
            _state.update { it.copy(loading = false, error = AppError.Unexpected("sessionId")) }
            return
        }
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            when (val result = repository.getSession(sessionId)) {
                is AppResult.Success -> {
                    turnStartedAt = SystemClock.elapsedRealtime()
                    _state.update { it.copy(loading = false, session = result.data, error = null) }
                }
                is AppResult.Failure -> _state.update { it.copy(loading = false, error = result.error) }
            }
        }
    }

    fun onInputChange(value: String) {
        _state.update { it.copy(input = value.take(1000), actionError = null) }
    }

    fun send(action: TutorAction) {
        val current = _state.value
        if (current.busy || current.session == null) return
        if (!TutorRules.canInteract(current.session)) return
        if (action == TutorAction.MESSAGE && current.input.isBlank()) return
        val text = if (action == TutorAction.MESSAGE) current.input.trim() else null
        val elapsed = (SystemClock.elapsedRealtime() - turnStartedAt).coerceIn(0, 3_600_000)
        _state.update {
            it.copy(
                busy = true,
                busyAction = action.apiValue,
                actionError = null,
                actionQuota = null,
                input = if (action == TutorAction.MESSAGE) "" else it.input,
            )
        }
        viewModelScope.launch {
            when (val result = repository.sendAction(sessionId, action, text, elapsed)) {
                is AppResult.Success -> {
                    turnStartedAt = SystemClock.elapsedRealtime()
                    _state.update {
                        it.copy(
                            busy = false,
                            busyAction = null,
                            session = result.data,
                            actionError = null,
                            hintLimitHit = if (action == TutorAction.HINT) it.hintLimitHit else it.hintLimitHit,
                        )
                    }
                }
                is AppResult.Failure -> {
                    val error = result.error
                    val code = (error as? AppError.Api)?.code
                    val quota = (error as? AppError.Api)?.quota?.takeIf {
                        code == "quota_exceeded" || code == "cost_limit_reached" || it.upgradeRequired
                    }
                    _state.update {
                        it.copy(
                            busy = false,
                            busyAction = null,
                            input = if (action == TutorAction.MESSAGE) current.input else it.input,
                            hintLimitHit = it.hintLimitHit ||
                                code == "hint_limit_reached" ||
                                code == "help_limit_reached",
                            explainLimitHit = it.explainLimitHit || code == "explain_limit_reached",
                            actionError = TutorRules.hintLimitMessage(error),
                            actionQuota = quota,
                        )
                    }
                }
            }
        }
    }

    fun rewind() {
        val current = _state.value
        if (current.busy || current.session == null) return
        _state.update { it.copy(busy = true, busyAction = "rewind", actionError = null, actionQuota = null) }
        viewModelScope.launch {
            when (val result = repository.rewind(sessionId)) {
                is AppResult.Success -> {
                    turnStartedAt = SystemClock.elapsedRealtime()
                    _state.update {
                        it.copy(
                            busy = false,
                            busyAction = null,
                            session = result.data,
                            actionError = null,
                            hintLimitHit = false,
                            explainLimitHit = false,
                        )
                    }
                }
                is AppResult.Failure -> _state.update {
                    it.copy(busy = false, busyAction = null, actionError = result.error.userMessage, actionQuota = null)
                }
            }
        }
    }

    fun clearActionError() = _state.update { it.copy(actionError = null, actionQuota = null) }

    fun markReported(messageId: String, ticketNumber: String) {
        _state.update { it.copy(reported = it.reported + (messageId to ticketNumber)) }
    }

    /** Reports exactly one assistant message; the dialog shows the full payload before sending. */
    suspend fun reportAiError(messageId: String, description: String): AppResult<AiReportCreated> {
        val session = _state.value.session ?: return AppResult.Failure(AppError.Unexpected("session"))
        return historyRepository.reportAiError(session.id, messageId, description)
    }
}

@Composable
fun TutorScreen(
    sessionId: String,
    onBack: () -> Unit,
    onOpenCatalog: () -> Unit,
    onOpenBilling: () -> Unit = {},
) {
    val vm: TutorViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    val session = state.session
    var showRewindDialog by remember { mutableStateOf(false) }
    var showSolveDialog by remember { mutableStateOf(false) }
    var reportTarget by remember { mutableStateOf<AiReportTarget?>(null) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .imePadding(),
    ) {
        EtTopBar(
            title = "ИИ-тьютор",
            subtitle = session?.let { "${it.mode.label} · ${it.task?.topic?.title ?: "Математика"}" },
            onBack = onBack,
        )
        when {
            state.loading && session == null -> FullScreenLoading(label = "Открываем диалог…")
            state.error != null && session == null -> AppErrorView(
                error = state.error!!,
                onRetry = vm::load,
                title = "Не удалось открыть занятие",
                secondaryLabel = "Назад",
                onSecondary = onBack,
                modifier = Modifier.fillMaxSize(),
            )
            session != null -> {
                TutorProgressHeader(session)
                HorizontalDivider(thickness = 1.dp, color = colors.outlineVariant)
                TutorConversation(
                    state = state,
                    session = session,
                    vm = vm,
                    onBack = onBack,
                    onOpenCatalog = onOpenCatalog,
                    onRequestRewind = { showRewindDialog = true },
                    onRequestSolve = { showSolveDialog = true },
                    onOpenBilling = onOpenBilling,
                    reported = state.reported,
                    onReport = { message ->
                        val s = state.session ?: return@TutorConversation
                        reportTarget = AiReportTarget(
                            sessionId = s.id,
                            taskId = s.task?.id,
                            messageId = message.id,
                            messageText = message.content,
                            sources = message.sources,
                            model = message.model,
                            promptVersion = message.promptVersion,
                            provider = message.provider,
                            messageCreatedAt = message.createdAt,
                        )
                    },
                    modifier = Modifier.weight(1f),
                )
            }
        }
    }

    if (showRewindDialog) {
        EtDialog(
            title = "Вернуться к предыдущему шагу?",
            message = "Последний ответ и реакция тьютора будут удалены. Если попытка уже была оценена, она перестанет учитываться в статистике.",
            confirmLabel = "Вернуться",
            dismissLabel = "Остаться",
            onConfirm = {
                showRewindDialog = false
                vm.rewind()
            },
            onDismiss = { showRewindDialog = false },
            icon = Icons.Rounded.Undo,
        )
    }

    if (showSolveDialog) {
        EtDialog(
            title = "Показать полное решение?",
            message = "Покажу правильный ответ и разбор по шагам. Задача будет отмечена как разобранная, а не решённая; попытки и подсказки станут недоступны.",
            confirmLabel = "Разобрать решение",
            dismissLabel = "Остаться",
            onConfirm = {
                showSolveDialog = false
                vm.send(TutorAction.SOLVE)
            },
            onDismiss = { showSolveDialog = false },
            icon = Icons.Rounded.AutoAwesome,
        )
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
}

@Composable
private fun TutorProgressHeader(session: TutorSession) {
    val colors = ExamTheme.colors
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(colors.surface)
            .padding(horizontal = Space.x4, vertical = Space.x3),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(Space.x4),
        ) {
            TutorCounter(
                label = "Попытки",
                value = "${session.attempts} из ${session.attemptsLimit}",
                modifier = Modifier.weight(1f),
            )
            TutorCounter(
                label = "Помощь",
                value = "${session.hintsUsed} из ${session.helpLimit}",
                modifier = Modifier.weight(1f),
            )
        }
        Spacer(Modifier.height(6.dp))
        Text(
            text = tutorProgressCaption(session),
            style = MaterialTheme.typography.bodySmall,
            color = colors.onSurfaceVariant,
        )
    }
}

@Composable
private fun TutorCounter(label: String, value: String, modifier: Modifier = Modifier) {
    val colors = ExamTheme.colors
    Column(modifier = modifier) {
        Text(
            text = label.uppercase(),
            style = MaterialTheme.typography.labelSmall,
            color = colors.muted,
        )
        Spacer(Modifier.height(2.dp))
        Text(
            text = value,
            style = MaterialTheme.typography.titleMedium,
            color = colors.onSurface,
            fontWeight = FontWeight.Bold,
        )
    }
}

private fun tutorProgressCaption(session: TutorSession): String = when {
    TutorRules.isFinished(session) && session.status == TutorStatus.SOLVED ->
        "Задача решена. Разбор и проверка — ниже."
    TutorRules.isFinished(session) ->
        "Разбор открыт. Попробуй похожее задание, чтобы закрепить способ."
    session.hintsUsed >= session.helpLimit ->
        "Шаги помощи закончились. Запиши ответ или открой разбор."
    !session.canHint && !session.canExplain ->
        "Шаги помощи закончились. Запиши ответ или открой разбор."
    !session.canHint && session.canExplain ->
        "Пошаговые подсказки уже открыты. Можно нажать «Объясни» или записать ответ."
    session.mode == TutorMode.PRACTICE ->
        "Практика: 1 подсказка и 1 объяснение. Они не считаются ошибкой и не уменьшают попытки."
    TutorRules.attemptsLeft(session) == 1 ->
        "Осталась последняя попытка. Подсказки и объяснение не уменьшают попытки."
    else ->
        "Подсказки и объяснение не считаются ошибкой. Правильный ответ — после " +
            "${session.attemptsLimit} попыток или в разборе."
}

@Composable
private fun TutorConversation(
    state: TutorUiState,
    session: TutorSession,
    vm: TutorViewModel,
    onBack: () -> Unit,
    onOpenCatalog: () -> Unit,
    onRequestRewind: () -> Unit,
    onRequestSolve: () -> Unit,
    onOpenBilling: () -> Unit,
    reported: Map<String, String>,
    onReport: (TutorMessage) -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    val listState = rememberLazyListState()
    val messages = session.messages
    val finished = TutorRules.isFinished(session)
    val hintDisabled = state.busy || state.hintLimitHit || !session.canHint
    val explainDisabled = state.busy || state.explainLimitHit || !session.canExplain
    val canSolve = session.canSolve && !state.busy && !finished
    val canSend = state.input.isNotBlank() && !state.busy && TutorRules.canInteract(session)

    LaunchedEffect(session.id, messages.size, session.status) {
        delay(80)
        val lastIndex = listState.layoutInfo.totalItemsCount - 1
        if (lastIndex >= 0) {
            runCatching { listState.animateScrollToItem(lastIndex) }
        }
    }

    Column(modifier = modifier.fillMaxWidth()) {
        LazyColumn(
            state = listState,
            modifier = Modifier.weight(1f).fillMaxWidth(),
            contentPadding = PaddingValues(horizontal = Space.x4, vertical = Space.x3),
            verticalArrangement = Arrangement.spacedBy(Space.x3),
        ) {
            session.task?.let { task ->
                item(key = "task") {
                    ExamCard(modifier = Modifier.fillMaxWidth()) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            PillTag(
                                text = "Задание №${task.examNumber}",
                                containerColor = colors.primaryContainer,
                                contentColor = colors.onPrimaryContainer,
                            )
                            Spacer(Modifier.width(8.dp))
                            Text(
                                text = task.topic.title,
                                style = MaterialTheme.typography.labelMedium,
                                color = colors.onSurfaceVariant,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        Spacer(Modifier.height(10.dp))
                        MathText(
                            text = task.statement,
                            style = MaterialTheme.typography.titleMedium,
                            color = colors.onSurface,
                        )
                    }
                }
            }
            items(messages, key = { it.id.ifBlank { it.hashCode().toString() } }) { message ->
                TutorBubble(
                    message = message,
                    reportedTicket = reported[message.id],
                    onReport = { onReport(message) },
                )
            }
            if (finished) {
                item(key = "terminal") {
                    TerminalBanner(session.status)
                }
            }
        }

        if (finished) {
            Surface(color = colors.surface, modifier = Modifier.fillMaxWidth()) {
                HorizontalDivider(thickness = 1.dp, color = colors.outlineVariant)
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .navigationBarsPadding()
                        .padding(horizontal = Space.x4, vertical = Space.x3),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    PrimaryButton(
                        text = if (session.status == TutorStatus.SOLVED) "К заданию" else "Попробовать ещё раз",
                        onClick = onBack,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SecondaryButton(
                            text = "В каталог",
                            onClick = onOpenCatalog,
                            modifier = Modifier.weight(1f),
                            enabled = !state.busy,
                        )
                        SecondaryButton(
                            text = "Шаг назад",
                            onClick = onRequestRewind,
                            modifier = Modifier.weight(1f),
                            enabled = session.canRewind && !state.busy,
                            icon = Icons.Rounded.Undo,
                        )
                    }
                    if (state.actionQuota != null) {
                        QuotaInfoBanner(quota = state.actionQuota, onUpgrade = onOpenBilling)
                    } else if (state.actionError != null) {
                        NoticeBanner(
                            text = state.actionError,
                            tone = NoticeTone.WARNING,
                            actionLabel = "Скрыть",
                            onAction = vm::clearActionError,
                        )
                    }
                }
            }
        } else {
            Surface(color = colors.surface, modifier = Modifier.fillMaxWidth()) {
                HorizontalDivider(thickness = 1.dp, color = colors.outlineVariant)
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .navigationBarsPadding()
                        .padding(horizontal = Space.x3, vertical = Space.x2),
                ) {
                    if (state.actionQuota != null) {
                        QuotaInfoBanner(
                            quota = state.actionQuota,
                            onUpgrade = onOpenBilling,
                            modifier = Modifier.padding(bottom = 8.dp),
                        )
                    } else if (state.actionError != null) {
                        NoticeBanner(
                            text = state.actionError,
                            tone = NoticeTone.WARNING,
                            actionLabel = "Скрыть",
                            onAction = vm::clearActionError,
                            modifier = Modifier.padding(bottom = 8.dp),
                        )
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        TutorActionButton(
                            icon = Icons.Rounded.Lightbulb,
                            label = "Подсказка",
                            enabled = !hintDisabled,
                            loading = state.busyAction == TutorAction.HINT.apiValue,
                            onClick = { vm.send(TutorAction.HINT) },
                            modifier = Modifier.weight(1f),
                        )
                        TutorActionButton(
                            icon = Icons.Rounded.AutoAwesome,
                            label = "Объясни",
                            enabled = !explainDisabled,
                            loading = state.busyAction == TutorAction.EXPLAIN.apiValue,
                            onClick = { vm.send(TutorAction.EXPLAIN) },
                            modifier = Modifier.weight(1f),
                        )
                        TutorActionButton(
                            icon = Icons.Rounded.Undo,
                            label = "Шаг назад",
                            enabled = session.canRewind && !state.busy,
                            loading = state.busyAction == "rewind",
                            onClick = onRequestRewind,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    Spacer(Modifier.height(8.dp))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.Bottom,
                    ) {
                        ExamTextField(
                            value = state.input,
                            onValueChange = vm::onInputChange,
                            placeholder = if (session.mode == TutorMode.PRACTICE) "Короткий ответ или вопрос…" else "Твой ответ или вопрос…",
                            enabled = !state.busy,
                            singleLine = false,
                            minLines = 1,
                            maxLines = 4,
                            modifier = Modifier.weight(1f),
                            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                            keyboardActions = KeyboardActions(onSend = { if (canSend) vm.send(TutorAction.MESSAGE) }),
                        )
                        Spacer(Modifier.width(6.dp))
                        if (state.busyAction == TutorAction.MESSAGE.apiValue) {
                            Box(
                                modifier = Modifier.size(48.dp),
                                contentAlignment = Alignment.Center,
                            ) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(22.dp),
                                    color = colors.primary,
                                    strokeWidth = 2.dp,
                                )
                            }
                        } else {
                            androidx.compose.material3.IconButton(
                                onClick = { vm.send(TutorAction.MESSAGE) },
                                enabled = canSend,
                                modifier = Modifier.size(48.dp),
                            ) {
                                Icon(
                                    imageVector = Icons.AutoMirrored.Rounded.Send,
                                    contentDescription = "Отправить сообщение",
                                    tint = if (canSend) colors.primary else colors.onDisabled,
                                )
                            }
                        }
                    }
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = if (session.mode == TutorMode.PRACTICE) {
                            "Практика: 1 подсказка и 1 объяснение. Вопрос не считается ошибкой и расходует шаг помощи."
                        } else {
                            "Вопрос не считается ответом — он расходует шаг помощи. Подсказки не уменьшают попытки."
                        },
                        style = MaterialTheme.typography.labelSmall,
                        color = colors.muted,
                    )
                    Spacer(Modifier.height(2.dp))
                    EtTextButton(
                        text = "Не получается? Разобрать решение",
                        onClick = onRequestSolve,
                        enabled = canSolve,
                        icon = Icons.Rounded.AutoAwesome,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }
    }
}

@Composable
private fun TutorActionButton(
    icon: ImageVector,
    label: String,
    enabled: Boolean,
    loading: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    Surface(
        onClick = onClick,
        enabled = enabled && !loading,
        modifier = modifier.heightIn(min = 48.dp),
        shape = RoundedCornerShape(Radii.pill),
        color = if (enabled) colors.surfaceVariant else colors.disabledContainer,
        border = BorderStroke(1.dp, if (enabled) colors.outlineVariant else colors.outlineVariant.copy(alpha = 0.5f)),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (loading) {
                CircularProgressIndicator(
                    modifier = Modifier.size(16.dp),
                    color = colors.primary,
                    strokeWidth = 2.dp,
                )
            } else {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = if (enabled) colors.primary else colors.onDisabled,
                    modifier = Modifier.size(18.dp),
                )
            }
            Spacer(Modifier.width(6.dp))
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = if (enabled) colors.onSurface else colors.onDisabled,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
private fun TutorBubble(
    message: TutorMessage,
    reportedTicket: String?,
    onReport: () -> Unit,
) {
    val colors = ExamTheme.colors
    val uriHandler = LocalUriHandler.current
    val isUser = message.role == MessageRole.USER
    val label = when {
        isUser -> null
        message.kind == MessageKind.HINT -> "Подсказка"
        message.kind == MessageKind.EXPLANATION -> "Объяснение"
        message.kind == MessageKind.SOLUTION -> "Разбор"
        message.kind == MessageKind.WELCOME -> "Тьютор"
        else -> "Тьютор"
    }
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start,
    ) {
        Column(
            modifier = Modifier.widthIn(max = 330.dp),
            horizontalAlignment = if (isUser) Alignment.End else Alignment.Start,
        ) {
            if (label != null) {
                Text(
                    text = label.uppercase(),
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                    modifier = Modifier.padding(start = 6.dp, bottom = 4.dp),
                )
            }
            Surface(
                shape = RoundedCornerShape(
                    topStart = Radii.lg,
                    topEnd = Radii.lg,
                    bottomStart = if (isUser) Radii.lg else Radii.xs,
                    bottomEnd = if (isUser) Radii.xs else Radii.lg,
                ),
                color = if (isUser) colors.primaryContainer else colors.surface,
                border = BorderStroke(1.dp, if (isUser) colors.primaryContainer else colors.outlineVariant),
            ) {
                Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 11.dp)) {
                    MathText(
                        text = message.content,
                        style = MaterialTheme.typography.bodyLarge,
                        color = if (isUser) colors.onPrimaryContainer else colors.onSurface,
                    )
                    val evaluation = message.evaluation
                    if (evaluation != null && message.kind != MessageKind.SOLUTION) {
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
                    }
                    val distinctSources = message.sources
                        .distinctBy { it.documentTitle ?: it.url ?: it.title }
                        .take(3)
                    if (!isUser && distinctSources.isNotEmpty()) {
                        Spacer(Modifier.height(10.dp))
                        HorizontalDivider(thickness = 1.dp, color = colors.outlineVariant)
                        Spacer(Modifier.height(8.dp))
                        Text(
                            text = "ПРОВЕРЕННЫЕ ИСТОЧНИКИ",
                            style = MaterialTheme.typography.labelSmall,
                            color = colors.muted,
                        )
                        distinctSources.forEach { source ->
                            TutorSourceLink(source = source, onOpen = { url ->
                                runCatching { uriHandler.openUri(url) }
                            })
                        }
                    }
                    val showVerification = !isUser && message.verification != null &&
                        (message.kind == MessageKind.SOLUTION || message.evaluation?.isCorrect == true)
                    if (showVerification && message.verification != null) {
                        Spacer(Modifier.height(8.dp))
                        VerificationDetails(
                            verification = message.verification,
                            showReferenceAnswer = message.kind == MessageKind.SOLUTION,
                        )
                    }
                    if (!isUser) {
                        val meta = buildList {
                            message.model?.takeIf { it.isNotBlank() }?.let { add("модель: $it") }
                            message.promptVersion?.takeIf { it.isNotBlank() }?.let { add("промпт: $it") }
                            message.responseTimeMs?.takeIf { it > 0 }?.let { add("ответ за $it мс") }
                        }
                        if (meta.isNotEmpty()) {
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = meta.joinToString(" · "),
                                style = MaterialTheme.typography.bodySmall,
                                color = colors.muted,
                            )
                        }
                        if (message.id.isNotBlank()) {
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
    }
}

@Composable
private fun TutorSourceLink(source: TutorSource, onOpen: (String) -> Unit) {
    val colors = ExamTheme.colors
    val url = source.url
    val clickable = url != null && url.startsWith("https://")
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .then(if (clickable) Modifier.clickable { onOpen(url!!) } else Modifier)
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
        Text(
            text = source.documentTitle ?: source.title,
            style = MaterialTheme.typography.labelMedium,
            color = if (clickable) colors.primary else colors.onSurfaceVariant,
            maxLines = 3,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun TerminalBanner(status: TutorStatus) {
    val colors = ExamTheme.colors
    val solved = status == TutorStatus.SOLVED
    val accent = if (solved) colors.success else colors.primary
    ExamCard(
        modifier = Modifier.fillMaxWidth(),
        borderColor = accent,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(
                imageVector = if (solved) Icons.Rounded.CheckCircle else Icons.Rounded.AutoAwesome,
                contentDescription = null,
                tint = accent,
                modifier = Modifier.size(26.dp),
            )
            Spacer(Modifier.width(10.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    text = TutorRules.statusBannerTitle(status),
                    style = MaterialTheme.typography.titleLarge,
                    color = colors.onSurface,
                )
                Spacer(Modifier.height(2.dp))
                Text(
                    text = TutorRules.statusBannerText(status),
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                )
            }
        }
    }
}
