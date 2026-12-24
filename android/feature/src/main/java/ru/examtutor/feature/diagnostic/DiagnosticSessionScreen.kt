package ru.examtutor.feature.diagnostic

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.RadioButtonDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtDialog
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTextStyles
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.Radii
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.core.math.MathText
import ru.examtutor.domain.model.AnswerFormat
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.Choice
import ru.examtutor.domain.model.DiagnosticQuestion
import ru.examtutor.domain.model.DiagnosticResult
import ru.examtutor.domain.model.DiagnosticStatus
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.TaskType
import ru.examtutor.domain.repository.DiagnosticRepository
import ru.examtutor.domain.util.AnswerUtils
import ru.examtutor.domain.util.DiagnosticRules
import ru.examtutor.domain.util.TaskLabels
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.FullScreenLoading
import javax.inject.Inject

data class DiagnosticSessionState(
    val loading: Boolean = true,
    val error: AppError? = null,
    val sessionId: String = "",
    val examType: ExamType? = null,
    val totalQuestions: Int = 10,
    val answeredCount: Int = 0,
    val progressPercent: Int = 0,
    val question: DiagnosticQuestion? = null,
    val remainingSeconds: Int = 900,
    val answer: String = "",
    val selectedChoice: String? = null,
    val validationError: String? = null,
    val submitting: Boolean = false,
    val submitError: String? = null,
    val timeUpHandling: Boolean = false,
    val timeUpError: String? = null,
    val finishedSessionId: String? = null,
)

@HiltViewModel
class DiagnosticSessionViewModel @Inject constructor(
    private val repository: DiagnosticRepository,
    private val resultCache: DiagnosticResultCache,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    private val sessionId: String = savedStateHandle.get<String>("sessionId").orEmpty()
    private val _state = MutableStateFlow(DiagnosticSessionState(sessionId = sessionId))
    val state: StateFlow<DiagnosticSessionState> = _state.asStateFlow()

    private var timerJob: Job? = null
    private var deadlineElapsed: Long = 0L
    private var questionShownAt: Long = android.os.SystemClock.elapsedRealtime()
    private var lastSyncAt: Long = 0L

    init {
        if (sessionId.isBlank()) {
            _state.update { it.copy(loading = false, error = AppError.Unexpected("Не указана сессия диагностики")) }
        } else {
            load()
        }
    }

    fun load() {
        timerJob?.cancel()
        _state.update { it.copy(loading = true, error = null, timeUpHandling = false, timeUpError = null, finishedSessionId = null) }
        viewModelScope.launch {
            when (val result = repository.get(sessionId)) {
                is AppResult.Success -> applySession(result.data, initial = true)
                is AppResult.Failure -> _state.update { it.copy(loading = false, error = result.error) }
            }
        }
    }

    private suspend fun applySession(session: ru.examtutor.domain.model.DiagnosticState, initial: Boolean) {
        val current = session.currentQuestion
        if (session.status == DiagnosticStatus.COMPLETED || current == null) {
            finishWith(session.result)
            return
        }
        val previousIndex = _state.value.question?.index
        val sameQuestion = previousIndex == current.index
        if (initial || !sameQuestion) {
            questionShownAt = android.os.SystemClock.elapsedRealtime()
        }
        _state.update {
            it.copy(
                loading = false,
                error = null,
                examType = session.examType,
                totalQuestions = session.totalQuestions,
                answeredCount = session.answeredCount,
                progressPercent = session.progressPercent,
                remainingSeconds = session.remainingSeconds,
                question = if (initial || !sameQuestion) session.currentQuestion else it.question,
                answer = if (initial || !sameQuestion) "" else it.answer,
                selectedChoice = if (initial || !sameQuestion) null else it.selectedChoice,
                validationError = if (initial || !sameQuestion) null else it.validationError,
                submitError = if (initial || !sameQuestion) null else it.submitError,
                submitting = false,
                timeUpHandling = false,
                timeUpError = null,
            )
        }
        startTimer(session.remainingSeconds)
    }

    private fun startTimer(remainingSeconds: Int) {
        timerJob?.cancel()
        deadlineElapsed = android.os.SystemClock.elapsedRealtime() + remainingSeconds.coerceAtLeast(0) * 1000L
        _state.update { it.copy(remainingSeconds = remainingSeconds.coerceAtLeast(0)) }
        timerJob = viewModelScope.launch {
            while (isActive) {
                val msLeft = deadlineElapsed - android.os.SystemClock.elapsedRealtime()
                val seconds = if (msLeft <= 0) 0 else ((msLeft + 999) / 1000).toInt()
                if (seconds != _state.value.remainingSeconds) {
                    _state.update {
                        if (it.finishedSessionId != null) it else it.copy(remainingSeconds = seconds)
                    }
                }
                if (msLeft <= 0) {
                    onTimeUp()
                    break
                }
                delay(200)
            }
        }
    }

    private suspend fun finishWith(result: DiagnosticResult?) {
        timerJob?.cancel()
        val finalResult = result ?: when (val r = repository.result(sessionId)) {
            is AppResult.Success -> r.data
            is AppResult.Failure -> {
                _state.update {
                    it.copy(
                        loading = false,
                        submitting = false,
                        timeUpHandling = it.timeUpHandling || it.question != null,
                        timeUpError = r.error.userMessage,
                        submitError = r.error.userMessage,
                        error = if (it.question == null) r.error else null,
                    )
                }
                return
            }
        }
        resultCache.put(finalResult)
        runCatching { repository.setActiveSessionId(null) }
        _state.update {
            it.copy(
                loading = false,
                submitting = false,
                timeUpHandling = false,
                timeUpError = null,
                submitError = null,
                error = null,
                question = null,
                finishedSessionId = finalResult.sessionId,
            )
        }
    }

    private fun onTimeUp() {
        val current = _state.value
        if (current.timeUpHandling || current.finishedSessionId != null) return
        timerJob?.cancel()
        _state.update {
            it.copy(
                remainingSeconds = 0,
                timeUpHandling = true,
                timeUpError = null,
                submitting = false,
                answer = "",
                validationError = null,
                submitError = null,
            )
        }
        viewModelScope.launch { finalizeAfterTimeUp() }
    }

    private suspend fun finalizeAfterTimeUp() {
        // The server finalizes the session lazily when asked after the deadline; retry briefly.
        repeat(3) { attempt ->
            when (val result = repository.get(sessionId)) {
                is AppResult.Success -> {
                    if (result.data.status == DiagnosticStatus.COMPLETED || result.data.currentQuestion == null) {
                        finishWith(result.data.result)
                        return
                    }
                }
                is AppResult.Failure -> {
                    if (attempt == 2) {
                        _state.update { it.copy(timeUpHandling = true, timeUpError = result.error.userMessage) }
                        return
                    }
                }
            }
            delay(800)
        }
        when (val result = repository.result(sessionId)) {
            is AppResult.Success -> finishWith(result.data)
            is AppResult.Failure -> _state.update { it.copy(timeUpHandling = true, timeUpError = result.error.userMessage) }
        }
    }

    fun retryTimeUp() {
        if (!_state.value.timeUpHandling) return
        _state.update { it.copy(timeUpError = null) }
        viewModelScope.launch { finalizeAfterTimeUp() }
    }

    fun sync() {
        val now = android.os.SystemClock.elapsedRealtime()
        val current = _state.value
        if (current.loading || current.submitting || current.timeUpHandling || current.finishedSessionId != null) return
        if (current.question == null) return
        if (now - lastSyncAt < 1500) return
        lastSyncAt = now
        viewModelScope.launch {
            when (val result = repository.get(sessionId)) {
                is AppResult.Success -> {
                    val session = result.data
                    val current = session.currentQuestion
                    if (session.status == DiagnosticStatus.COMPLETED || current == null) {
                        finishWith(session.result)
                    } else {
                        val currentIndex = _state.value.question?.index
                        val sameQuestion = currentIndex == current.index
                        deadlineElapsed = android.os.SystemClock.elapsedRealtime() + session.remainingSeconds.coerceAtLeast(0) * 1000L
                        _state.update {
                            it.copy(
                                remainingSeconds = session.remainingSeconds.coerceAtLeast(0),
                                answeredCount = session.answeredCount,
                                totalQuestions = session.totalQuestions,
                                progressPercent = session.progressPercent,
                                question = if (sameQuestion) it.question else session.currentQuestion,
                                answer = if (sameQuestion) it.answer else "",
                                selectedChoice = if (sameQuestion) it.selectedChoice else null,
                                submitError = if (sameQuestion) it.submitError else null,
                            )
                        }
                        if (timerJob?.isActive != true) startTimer(session.remainingSeconds)
                    }
                }
                is AppResult.Failure -> {
                    val error = result.error
                    val notFound = error is AppError.Api && (error.code == "diagnostic_not_found" || error.httpStatus == 404)
                    if (notFound) {
                        timerJob?.cancel()
                        _state.update { it.copy(question = null, loading = false, error = error) }
                    }
                    // Other failures (network) keep the local countdown and the current answer.
                }
            }
        }
    }

    fun onAnswerChange(value: String) {
        if (value.length > AnswerUtils.MAX_LENGTH + 50) return
        _state.update { it.copy(answer = value, validationError = null, submitError = null, selectedChoice = null) }
    }

    fun selectChoice(key: String) {
        _state.update {
            if (it.submitting || it.timeUpHandling) it
            else it.copy(answer = key, selectedChoice = key, validationError = null, submitError = null)
        }
    }

    fun submit() {
        val current = _state.value
        val question = current.question ?: return
        if (current.submitting || current.timeUpHandling || current.finishedSessionId != null) return
        val validation = AnswerUtils.validate(current.answer)
        if (validation != null) {
            _state.update { it.copy(validationError = validation) }
            return
        }
        _state.update { it.copy(submitting = true, submitError = null, validationError = null) }
        val elapsed = (android.os.SystemClock.elapsedRealtime() - questionShownAt).coerceIn(0L, 3_600_000L)
        viewModelScope.launch {
            when (val result = repository.answer(sessionId, question.taskId, AnswerUtils.forSubmit(current.answer), elapsed)) {
                is AppResult.Success -> {
                    val response = result.data
                    if (response.status == DiagnosticStatus.COMPLETED || response.nextQuestion == null) {
                        finishWith(response.result)
                    } else {
                        questionShownAt = android.os.SystemClock.elapsedRealtime()
                        _state.update {
                            it.copy(
                                submitting = false,
                                answeredCount = response.answeredCount,
                                totalQuestions = response.totalQuestions,
                                progressPercent = response.progressPercent,
                                question = response.nextQuestion,
                                answer = "",
                                selectedChoice = null,
                                validationError = null,
                                submitError = null,
                            )
                        }
                        if (timerJob?.isActive != true) {
                            val remaining = ((deadlineElapsed - android.os.SystemClock.elapsedRealtime() + 999) / 1000).toInt().coerceAtLeast(0)
                            startTimer(remaining)
                        }
                    }
                }
                is AppResult.Failure -> {
                    val error = result.error
                    val code = (error as? AppError.Api)?.code
                    when (code) {
                        "diagnostic_expired", "diagnostic_already_completed" -> {
                            _state.update { it.copy(submitting = false) }
                            onTimeUp()
                        }
                        "diagnostic_wrong_task" -> {
                            _state.update { it.copy(submitting = false, submitError = "Вопрос уже сменился — загружаем актуальный.") }
                            lastSyncAt = 0L
                            sync()
                        }
                        "diagnostic_not_found" -> {
                            timerJob?.cancel()
                            _state.update { it.copy(submitting = false, question = null, error = error) }
                        }
                        else -> _state.update { it.copy(submitting = false, submitError = error.userMessage) }
                    }
                }
            }
        }
    }
}

@Composable
fun DiagnosticSessionScreen(
    onExit: () -> Unit,
    onFinished: (String) -> Unit,
    onHome: () -> Unit,
) {
    val vm: DiagnosticSessionViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var showExitDialog by rememberSaveable { mutableStateOf(false) }

    LaunchedEffect(state.finishedSessionId) {
        state.finishedSessionId?.let(onFinished)
    }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.sync() }
    BackHandler(enabled = state.question != null && state.finishedSessionId == null) {
        showExitDialog = true
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .windowInsetsPadding(WindowInsets.systemBars.union(WindowInsets.ime)),
    ) {
        EtTopBar(
            title = "Диагностика",
            subtitle = state.examType?.let { "${it.label} · Математика" } ?: "Математика",
            onClose = { showExitDialog = true },
            actions = {
                if (state.question != null || state.timeUpHandling) {
                    TimerPill(seconds = state.remainingSeconds)
                }
            },
        )

        when {
            state.loading -> FullScreenLoading(Modifier.weight(1f), label = "Загружаем вопрос…")

            state.error != null && state.question == null -> {
                val error = state.error!!
                val notFound = error is AppError.Api && (
                    error.code == "diagnostic_not_found" || error.code == "not_found" || error.httpStatus == 404
                    )
                Column(
                    modifier = Modifier.weight(1f).padding(horizontal = Space.x4),
                    verticalArrangement = Arrangement.Center,
                ) {
                    AppErrorView(
                        error = error,
                        onRetry = if (notFound) null else vm::load,
                        title = if (notFound) "Диагностика не найдена" else "Не удалось загрузить диагностику",
                        secondaryLabel = "На главную",
                        onSecondary = onHome,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (notFound) {
                        Spacer(Modifier.height(Space.x2))
                        Text(
                            "Возможно, время вышло или попытка уже завершена. Начни новую диагностику с главной.",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                            textAlign = TextAlign.Center,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }

            state.timeUpHandling -> TimeUpContent(
                error = state.timeUpError,
                onRetry = vm::retryTimeUp,
                onHome = onHome,
                modifier = Modifier.weight(1f),
            )

            state.question != null -> {
                val question = state.question!!
                Column(Modifier.weight(1f).fillMaxWidth()) {
                    Column(Modifier.padding(horizontal = Space.x4)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                text = DiagnosticRules.questionCounter(question.index, state.totalQuestions),
                                style = MaterialTheme.typography.titleSmall,
                                color = colors.onSurface,
                                modifier = Modifier.weight(1f),
                            )
                            Text(
                                text = "Отвечено ${state.answeredCount} из ${state.totalQuestions}",
                                style = MaterialTheme.typography.labelMedium,
                                color = colors.muted,
                            )
                        }
                        Spacer(Modifier.height(8.dp))
                        EtLinearProgress(
                            progress = if (state.totalQuestions > 0) state.answeredCount.toFloat() / state.totalQuestions else 0f,
                            height = 6.dp,
                            contentDescription = "Отвечено ${state.answeredCount} из ${state.totalQuestions}",
                        )
                    }
                    Box(Modifier.weight(1f).fillMaxWidth()) {
                        AnimatedContent(
                            targetState = state.question,
                            contentKey = { it?.index ?: -1 },
                            transitionSpec = {
                                (fadeIn(androidx.compose.animation.core.tween(220)) + slideInVertically(androidx.compose.animation.core.tween(260)) { it / 14 }) togetherWith
                                    (fadeOut(androidx.compose.animation.core.tween(140)) + slideOutVertically(androidx.compose.animation.core.tween(160)) { -it / 14 })
                            },
                            label = "diagnosticQuestion",
                        ) { displayed ->
                            if (displayed != null) {
                                DiagnosticQuestionBody(
                                    question = displayed,
                                    state = state,
                                    onAnswerChange = vm::onAnswerChange,
                                    onSelectChoice = vm::selectChoice,
                                    onSubmit = vm::submit,
                                )
                            }
                        }
                    }
                    Surface(color = colors.bg, modifier = Modifier.fillMaxWidth()) {
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = Space.x4, vertical = Space.x3),
                        ) {
                            if (state.submitError != null) {
                                AppInlineError(
                                    message = state.submitError.orEmpty(),
                                    onRetry = vm::submit,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Spacer(Modifier.height(Space.x2))
                            }
                            PrimaryButton(
                                text = "Ответить",
                                onClick = vm::submit,
                                loading = state.submitting,
                                enabled = state.answer.isNotBlank() && !state.submitting,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    }
                }
            }

            else -> FullScreenLoading(Modifier.weight(1f))
        }
    }

    if (showExitDialog) {
        EtDialog(
            title = "Выйти из диагностики?",
            message = DiagnosticRules.exitWarning(),
            confirmLabel = "Выйти",
            onConfirm = {
                showExitDialog = false
                onExit()
            },
            onDismiss = { showExitDialog = false },
            dismissLabel = "Продолжить",
        )
    }
}

@Composable
private fun TimerPill(seconds: Int) {
    val colors = ExamTheme.colors
    val urgent = DiagnosticRules.isUrgent(seconds)
    val expired = seconds <= 0
    val container = when {
        expired -> colors.errorContainer
        urgent -> colors.warningContainer
        else -> colors.surfaceVariant
    }
    val content = when {
        expired -> colors.onErrorContainer
        urgent -> colors.onWarningContainer
        else -> colors.onSurface
    }
    Surface(
        shape = RoundedCornerShape(999.dp),
        color = container,
        contentColor = content,
        modifier = Modifier.padding(end = 8.dp).semantics {
            contentDescription = when {
                expired -> "Время вышло"
                urgent -> "Осталось меньше минуты: ${DiagnosticRules.timerText(seconds)}"
                else -> "Осталось времени: ${DiagnosticRules.timerText(seconds)}"
            }
        },
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(if (expired) Icons.Rounded.Timer else Icons.Rounded.Schedule, contentDescription = null, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
            Text(text = DiagnosticRules.timerText(seconds), style = ExamTextStyles.timer, color = content)
        }
    }
}

@Composable
private fun TimeUpContent(
    error: String?,
    onRetry: () -> Unit,
    onHome: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    Column(
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.x4),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Box(
            modifier = Modifier.size(88.dp).clip(CircleShape).background(colors.warningContainer),
            contentAlignment = Alignment.Center,
        ) {
            Icon(Icons.Rounded.Timer, contentDescription = null, tint = colors.onWarningContainer, modifier = Modifier.size(42.dp))
        }
        Spacer(Modifier.height(Space.x5))
        Text(
            text = "Время вышло",
            style = MaterialTheme.typography.headlineSmall,
            color = colors.onSurface,
            textAlign = TextAlign.Center,
        )
        Spacer(Modifier.height(Space.x2))
        if (error == null) {
            Text(
                text = "Ответы сохранены. Считаем результат диагностики…",
                style = MaterialTheme.typography.bodyLarge,
                color = colors.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
            Spacer(Modifier.height(Space.x5))
            CircularProgressIndicator(color = colors.primary, strokeWidth = 3.dp)
        } else {
            Text(
                text = "Ответы сохранены, но результат пока не удалось получить. ${error}",
                style = MaterialTheme.typography.bodyLarge,
                color = colors.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
            Spacer(Modifier.height(Space.x5))
            PrimaryButton(
                text = "Получить результат",
                onClick = onRetry,
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(Space.x2))
            EtTextButton(text = "На главную", onClick = onHome)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DiagnosticQuestionBody(
    question: DiagnosticQuestion,
    state: DiagnosticSessionState,
    onAnswerChange: (String) -> Unit,
    onSelectChoice: (String) -> Unit,
    onSubmit: () -> Unit,
) {
    val colors = ExamTheme.colors
    val choices = question.choices
    val isChoice = question.taskType == TaskType.SINGLE_CHOICE && !choices.isNullOrEmpty()
    val isOpen = question.taskType == TaskType.OPEN_RESPONSE && !isChoice
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = Space.x4),
    ) {
        Spacer(Modifier.height(Space.x4))
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            PillTag(text = question.topic.title)
            PillTag(text = "№ ${question.examNumber}")
            PillTag(
                text = TaskLabels.difficultyLabel(question.difficulty),
                containerColor = when (question.difficulty) {
                    1, 2 -> colors.successContainer
                    3 -> colors.primaryContainer
                    else -> colors.accentContainer
                },
                contentColor = when (question.difficulty) {
                    1, 2 -> colors.onSuccessContainer
                    3 -> colors.onPrimaryContainer
                    else -> colors.onAccentContainer
                },
            )
        }
        Spacer(Modifier.height(Space.x3))
        ExamCard(
            modifier = Modifier.fillMaxWidth(),
            containerColor = colors.surface,
            contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp),
        ) {
            MathText(
                text = question.statement,
                style = MaterialTheme.typography.bodyLarge,
                color = colors.onSurface,
                codeBackground = colors.surfaceVariant,
            )
            if (question.unit != null) {
                Spacer(Modifier.height(10.dp))
                Text(
                    text = "Ответ укажи в единицах: ${question.unit}",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.muted,
                )
            }
        }
        Spacer(Modifier.height(Space.x5))

        if (isChoice) {
            Text(
                text = "Выбери один вариант ответа",
                style = MaterialTheme.typography.labelLarge,
                color = colors.onSurfaceVariant,
            )
            Spacer(Modifier.height(Space.x2))
            Column(
                modifier = Modifier.selectableGroup(),
                verticalArrangement = Arrangement.spacedBy(Space.x2),
            ) {
                choices.orEmpty().forEach { choice ->
                    DiagnosticOption(
                        choice = choice,
                        selected = state.selectedChoice == choice.key,
                        enabled = !state.submitting,
                        onClick = { onSelectChoice(choice.key) },
                    )
                }
            }
        } else {
            if (isOpen) {
                Text(
                    text = "В диагностике запиши только итоговый ответ — развёрнутое решение сейчас не требуется.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(Space.x2))
            }
            ExamTextField(
                value = state.answer,
                onValueChange = onAnswerChange,
                label = "Твой ответ",
                placeholder = when {
                    question.answerFormat == AnswerFormat.DECIMAL -> "Например, 16,12"
                    question.answerFormat == AnswerFormat.INTEGER -> "Например, 42"
                    else -> "Введи ответ как в условии"
                },
                error = state.validationError,
                helper = when {
                    question.unit != null -> "Единица измерения: ${question.unit}"
                    isOpen -> "В диагностике нужен только итоговый ответ (число)."
                    question.answerFormat == AnswerFormat.TEXT -> "Введи ответ в том формате, как в условии: число, последовательность цифр или корни через «;»."
                    question.answerFormat == AnswerFormat.INTEGER -> "Введи целое число; если ответ отрицательный — добавь минус."
                    question.answerFormat == AnswerFormat.DECIMAL -> "Можно ввести число с запятой или точкой, а также дробь."
                    else -> ""
                },
                enabled = !state.submitting && !state.timeUpHandling,
                singleLine = true,
                keyboardOptions = KeyboardOptions(
                    keyboardType = when {
                        question.answerFormat == AnswerFormat.INTEGER -> KeyboardType.Number
                        question.answerFormat == AnswerFormat.DECIMAL -> KeyboardType.Decimal
                        else -> KeyboardType.Text
                    },
                    imeAction = ImeAction.Done,
                ),
                keyboardActions = KeyboardActions(onDone = { if (state.answer.isNotBlank() && !state.submitting) onSubmit() }),
                textStyle = MaterialTheme.typography.bodyLarge,
            )
        }
        Spacer(Modifier.height(Space.x4))
        Row(verticalAlignment = Alignment.Top) {
            Icon(Icons.Rounded.Lock, contentDescription = null, tint = colors.muted, modifier = Modifier.size(15.dp).padding(top = 2.dp))
            Spacer(Modifier.width(6.dp))
            Text(
                text = "Правильность ответа покажем после завершения диагностики. Ответы можно менять до отправки — после «Ответить» вопрос уже не изменится.",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
        Spacer(Modifier.height(Space.x6))
    }
}

@Composable
private fun DiagnosticOption(
    choice: Choice,
    selected: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    val colors = ExamTheme.colors
    val shape = RoundedCornerShape(Radii.md)
    val container = if (selected) colors.primaryContainer else colors.surface
    val border = if (selected) BorderStroke(2.dp, colors.primary) else BorderStroke(1.dp, colors.outline)
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 56.dp)
            .selectable(
                selected = selected,
                onClick = onClick,
                enabled = enabled,
                role = Role.RadioButton,
            ),
        shape = shape,
        color = container,
        border = border,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            RadioButton(
                selected = selected,
                onClick = null,
                enabled = enabled,
                colors = RadioButtonDefaults.colors(
                    selectedColor = colors.primary,
                    unselectedColor = colors.outline,
                    disabledSelectedColor = colors.onDisabled,
                    disabledUnselectedColor = colors.onDisabled,
                ),
            )
            Spacer(Modifier.width(4.dp))
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = if (selected) colors.primary else colors.surfaceVariant,
                contentColor = if (selected) colors.onPrimary else colors.onSurfaceVariant,
            ) {
                Text(
                    text = choice.key,
                    style = MaterialTheme.typography.labelMedium,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                )
            }
            Spacer(Modifier.width(10.dp))
            Box(Modifier.weight(1f)) {
                MathText(
                    text = choice.text,
                    style = MaterialTheme.typography.bodyLarge,
                    color = if (selected) colors.onPrimaryContainer else colors.onSurface,
                    codeBackground = if (selected) colors.onPrimary.copy(alpha = 0.12f) else colors.surfaceVariant,
                )
            }
        }
    }
}
