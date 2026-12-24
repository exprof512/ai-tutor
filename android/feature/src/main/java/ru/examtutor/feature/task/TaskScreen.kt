package ru.examtutor.feature.task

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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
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
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.Radii
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.core.math.MathText
import ru.examtutor.domain.model.AnswerFormat
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.AttemptResult
import ru.examtutor.domain.model.Choice
import ru.examtutor.domain.model.MasteryStatus
import ru.examtutor.domain.model.Task
import ru.examtutor.domain.model.TaskMode
import ru.examtutor.domain.model.TaskType
import ru.examtutor.domain.model.TutorMode
import ru.examtutor.domain.model.TutorSession
import ru.examtutor.domain.repository.CatalogRepository
import ru.examtutor.domain.repository.TutorRepository
import ru.examtutor.domain.util.AnswerUtils
import ru.examtutor.domain.util.TaskLabels
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.QuotaUpgradeNotice
import ru.examtutor.feature.components.VerificationDetails
import ru.examtutor.feature.components.FullScreenLoading
import javax.inject.Inject

data class TaskUiState(
    val loading: Boolean = true,
    val task: Task? = null,
    val error: AppError? = null,
    val mode: TaskMode = TaskMode.LEARNING,
    val answer: String = "",
    val reasoning: String = "",
    val inputError: String? = null,
    val reasoningError: String? = null,
    val submitting: Boolean = false,
    val result: AttemptResult? = null,
    val attemptError: AppError? = null,
    val startingTutor: Boolean = false,
    val actionError: AppError? = null,
)

@HiltViewModel
class TaskViewModel @Inject constructor(
    private val catalog: CatalogRepository,
    private val tutor: TutorRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    private val taskId: String = savedStateHandle.get<String>("taskId").orEmpty()
    private val openedAt: Long = SystemClock.elapsedRealtime()
    private val _state = MutableStateFlow(TaskUiState())
    val state: StateFlow<TaskUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        if (taskId.isBlank()) {
            _state.update { it.copy(loading = false, error = AppError.Unexpected("taskId")) }
            return
        }
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            when (val result = catalog.task(taskId)) {
                is AppResult.Success -> _state.update { it.copy(loading = false, task = result.data) }
                is AppResult.Failure -> _state.update { it.copy(loading = false, error = result.error) }
            }
        }
    }

    fun setMode(mode: TaskMode) {
        if (_state.value.result != null || _state.value.submitting || _state.value.startingTutor) return
        _state.update {
            it.copy(
                mode = mode,
                inputError = null,
                reasoningError = null,
                attemptError = null,
                actionError = null,
            )
        }
    }

    fun onAnswerChange(value: String) {
        _state.update { it.copy(answer = value.take(AnswerUtils.MAX_LENGTH), inputError = null, attemptError = null) }
    }

    fun onReasoningChange(value: String) {
        _state.update { it.copy(reasoning = value.take(MAX_REASONING_LENGTH), reasoningError = null, attemptError = null) }
    }

    fun selectChoice(key: String) {
        _state.update { it.copy(answer = key, inputError = null, attemptError = null) }
    }

    fun submit() {
        val current = _state.value
        val task = current.task ?: return
        if (current.submitting) return
        val choices = task.choices
        val validation = AnswerUtils.validate(current.answer) ?: if (
            choices != null && choices.none { it.key == current.answer }
        ) "Выбери один из вариантов ответа." else null
        if (validation != null) {
            _state.update { it.copy(inputError = validation) }
            return
        }
        val isOpenResponse = task.taskType == TaskType.OPEN_RESPONSE
        if (isOpenResponse && current.reasoning.isBlank()) {
            _state.update {
                it.copy(reasoningError = "Запиши решение и рассуждение — это обязательная часть развёрнутого ответа.")
            }
            return
        }
        val mode = if (current.mode == TaskMode.LEARNING) TaskMode.PRACTICE else current.mode
        _state.update { it.copy(submitting = true, inputError = null, attemptError = null, actionError = null) }
        viewModelScope.launch {
            val elapsed = (SystemClock.elapsedRealtime() - openedAt).coerceIn(0, 3_600_000)
            when (
                val result = catalog.submitAttempt(
                    taskId = task.id,
                    answer = AnswerUtils.forSubmit(current.answer),
                    reasoning = current.reasoning.trim().takeIf { isOpenResponse && it.isNotBlank() },
                    mode = mode,
                    responseTimeMs = elapsed,
                )
            ) {
                is AppResult.Success -> _state.update { it.copy(submitting = false, result = result.data) }
                is AppResult.Failure -> _state.update { it.copy(submitting = false, attemptError = result.error) }
            }
        }
    }

    fun startTutor(mode: TutorMode, onReady: (TutorSession) -> Unit) {
        val task = _state.value.task ?: return
        if (_state.value.startingTutor) return
        _state.update { it.copy(startingTutor = true, actionError = null) }
        viewModelScope.launch {
            when (val result = tutor.createSession(task.id, mode)) {
                is AppResult.Success -> {
                    _state.update { it.copy(startingTutor = false) }
                    onReady(result.data)
                }
                is AppResult.Failure -> _state.update { it.copy(startingTutor = false, actionError = result.error) }
            }
        }
    }

    fun clearActionError() = _state.update { it.copy(actionError = null) }

    private companion object {
        const val MAX_REASONING_LENGTH = 4000
    }
}

@Composable
fun TaskScreen(
    taskId: String,
    onBack: () -> Unit,
    onOpenTutor: (String) -> Unit,
    onOpenBilling: () -> Unit = {},
) {
    val vm: TaskViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    val task = state.task

    Column(
        modifier = Modifier.fillMaxSize().background(colors.bg),
    ) {
        EtTopBar(
            title = task?.let { "Задание №${it.examNumber}" } ?: "Задание",
            subtitle = task?.let { "${it.examType.fullLabel} · ${it.topic.title}" },
            onBack = onBack,
        )
        when {
            state.loading && task == null -> FullScreenLoading(label = "Загружаем задание…")
            state.error != null && task == null -> AppErrorView(
                error = state.error!!,
                onRetry = vm::load,
                title = "Не удалось открыть задание",
                modifier = Modifier.fillMaxSize(),
            )
            task != null -> TaskContent(
                state = state,
                task = task,
                vm = vm,
                onBack = onBack,
                onOpenTutor = onOpenTutor,
                onOpenBilling = onOpenBilling,
            )
        }
    }
}

@Composable
private fun TaskContent(
    state: TaskUiState,
    task: Task,
    vm: TaskViewModel,
    onBack: () -> Unit,
    onOpenTutor: (String) -> Unit,
    onOpenBilling: () -> Unit,
) {
    val colors = ExamTheme.colors
    var expandedSource by remember { mutableStateOf(false) }
    val choices = task.choices
    val sourceUrl = task.source.url

    LazyColumn(
        modifier = Modifier.fillMaxSize().imePadding(),
        contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x3, bottom = Space.x8),
        verticalArrangement = Arrangement.spacedBy(Space.x3),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                PillTag(text = "№${task.examNumber}", containerColor = colors.primaryContainer, contentColor = colors.onPrimaryContainer)
                PillTag(text = TaskLabels.difficultyLabel(task.difficulty))
                if (task.isVerified) PillTag(text = "Проверено")
            }
        }

        item {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    text = "УСЛОВИЕ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(8.dp))
                MathText(
                    text = task.statement,
                    style = MaterialTheme.typography.titleMedium,
                    color = colors.onSurface,
                )
                if (task.unit != null) {
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = "Единицы ответа: ${task.unit}",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.onSurfaceVariant,
                    )
                }
                Spacer(Modifier.height(12.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = Icons.Rounded.Lightbulb,
                        contentDescription = null,
                        tint = colors.accent,
                        modifier = Modifier.size(16.dp),
                    )
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = if (task.source.kind == "official_fipi") "Источник: ФИПИ" else "Источник: ${task.source.label}",
                        style = MaterialTheme.typography.labelMedium,
                        color = colors.onSurfaceVariant,
                    )
                }
                if (sourceUrl != null && expandedSource) {
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = sourceUrl,
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.primary,
                    )
                }
                if (task.source.url != null) {
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = if (expandedSource) "Свернуть источник" else "Показать ссылку на первоисточник",
                        style = MaterialTheme.typography.labelMedium,
                        color = colors.primary,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { expandedSource = !expandedSource }
                            .padding(vertical = 8.dp),
                    )
                }
            }
        }

        val result = state.result
        if (result == null) {
            item {
                Text(
                    text = "ВЫБЕРИ РЕЖИМ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(6.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    TaskMode.entries.forEach { mode ->
                        FilterPill(
                            text = mode.label,
                            selected = state.mode == mode,
                            onClick = { vm.setMode(mode) },
                            modifier = Modifier.weight(1f),
                            enabled = !state.submitting && !state.startingTutor,
                        )
                    }
                }
                Spacer(Modifier.height(8.dp))
                Text(
                    text = modeDescription(state.mode),
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                )
            }

            if (state.mode != TaskMode.LEARNING) {
                item {
                    if (choices != null) {
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            choices.forEach { choice ->
                                ChoiceRow(
                                    choice = choice,
                                    selected = state.answer == choice.key,
                                    enabled = !state.submitting,
                                    onClick = { vm.selectChoice(choice.key) },
                                )
                            }
                        }
                    } else {
                        val isOpenResponse = task.taskType == TaskType.OPEN_RESPONSE
                        if (isOpenResponse) {
                            Text(
                                text = "РЕШЕНИЕ И РАССУЖДЕНИЕ",
                                style = MaterialTheme.typography.labelSmall,
                                color = colors.muted,
                            )
                            Spacer(Modifier.height(6.dp))
                            ExamTextField(
                                value = state.reasoning,
                                onValueChange = vm::onReasoningChange,
                                label = "Решение и рассуждение",
                                placeholder = "Запиши ход решения по шагам и итоговый ответ",
                                error = state.reasoningError,
                                helper = "Решение сохранится в истории. Автоматически проверяется итоговый ответ; соответствие критериям отмечается как ручная проверка.",
                                enabled = !state.submitting,
                                singleLine = false,
                                minLines = 4,
                                maxLines = 8,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Text),
                            )
                            Spacer(Modifier.height(10.dp))
                        }
                        ExamTextField(
                            value = state.answer,
                            onValueChange = vm::onAnswerChange,
                            label = if (isOpenResponse) "Итоговый ответ" else "Твой ответ",
                            placeholder = taskAnswerPlaceholder(task),
                            error = state.inputError,
                            helper = taskAnswerHelper(task, state.mode),
                            enabled = !state.submitting,
                            keyboardOptions = KeyboardOptions(
                                keyboardType = when (task.answerFormat) {
                                    AnswerFormat.INTEGER -> KeyboardType.Number
                                    AnswerFormat.DECIMAL -> KeyboardType.Decimal
                                    else -> KeyboardType.Text
                                },
                            ),
                        )
                    }
                    if (state.attemptError != null) {
                        Spacer(Modifier.height(8.dp))
                        val error = state.attemptError
                        val quota = (error as? AppError.Api)?.quota
                        val isQuota = (error as? AppError.Api)?.code in setOf("quota_exceeded", "cost_limit_reached") ||
                            quota?.upgradeRequired == true
                        if (quota != null && isQuota) {
                            QuotaUpgradeNotice(error = error, onUpgrade = onOpenBilling)
                        } else {
                            AppInlineError(
                                error = error,
                                onRetry = vm::submit,
                            )
                        }
                    }
                    Spacer(Modifier.height(12.dp))
                    PrimaryButton(
                        text = if (state.mode == TaskMode.EXAM) "Сдать ответ" else "Проверить ответ",
                        onClick = vm::submit,
                        modifier = Modifier.fillMaxWidth(),
                        loading = state.submitting,
                        enabled = !state.startingTutor && state.answer.isNotBlank(),
                        icon = Icons.Rounded.CheckCircle,
                    )
                    if (state.mode == TaskMode.PRACTICE) {
                        Spacer(Modifier.height(8.dp))
                        SecondaryButton(
                            text = "Разобрать с тьютором",
                            onClick = { vm.startTutor(TutorMode.PRACTICE) { onOpenTutor(it.id) } },
                            modifier = Modifier.fillMaxWidth(),
                            loading = state.startingTutor,
                            enabled = !state.submitting,
                            icon = Icons.Rounded.AutoAwesome,
                        )
                    }
                }
            } else {
                item {
                    if (state.actionError != null) {
                        val error = state.actionError
                        val quota = (error as? AppError.Api)?.quota
                        val isQuota = (error as? AppError.Api)?.code in setOf("quota_exceeded", "cost_limit_reached") ||
                            quota?.upgradeRequired == true
                        if (quota != null && isQuota) {
                            QuotaUpgradeNotice(error = error, onUpgrade = onOpenBilling, onDismiss = vm::clearActionError)
                        } else {
                            AppInlineError(error = error)
                        }
                        Spacer(Modifier.height(8.dp))
                    }
                    PrimaryButton(
                        text = "Начать с тьютором",
                        onClick = { vm.startTutor(TutorMode.LEARNING) { onOpenTutor(it.id) } },
                        modifier = Modifier.fillMaxWidth(),
                        loading = state.startingTutor,
                        icon = Icons.Rounded.AutoAwesome,
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = "Тьютор задаёт наводящие вопросы, даёт одну подсказку за раз и не показывает ответ, пока ты не попробуешь сам. Подробный разбор — после трёх неудачных попыток.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.onSurfaceVariant,
                    )
                }
            }
        } else {
            item {
                AttemptResultCard(result = result, answerFormat = task.answerFormat)
            }
            item {
                if (state.actionError != null) {
                    val error = state.actionError
                    val quota = (error as? AppError.Api)?.quota
                    val isQuota = (error as? AppError.Api)?.code in setOf("quota_exceeded", "cost_limit_reached") ||
                        quota?.upgradeRequired == true
                    if (quota != null && isQuota) {
                        QuotaUpgradeNotice(error = error, onUpgrade = onOpenBilling, onDismiss = vm::clearActionError)
                    } else {
                        AppInlineError(error = error)
                    }
                    Spacer(Modifier.height(8.dp))
                }
                if (!result.isCorrect) {
                    PrimaryButton(
                        text = "Разобрать с тьютором",
                        onClick = { vm.startTutor(TutorMode.LEARNING) { onOpenTutor(it.id) } },
                        modifier = Modifier.fillMaxWidth(),
                        loading = state.startingTutor,
                        icon = Icons.Rounded.AutoAwesome,
                    )
                    Spacer(Modifier.height(8.dp))
                    SecondaryButton(
                        text = "К каталогу",
                        onClick = onBack,
                        modifier = Modifier.fillMaxWidth(),
                        enabled = !state.startingTutor,
                    )
                } else {
                    PrimaryButton(
                        text = "Готово",
                        onClick = onBack,
                        modifier = Modifier.fillMaxWidth(),
                        icon = Icons.Rounded.CheckCircle,
                    )
                }
            }
        }
    }
}

private fun modeDescription(mode: TaskMode): String = when (mode) {
    TaskMode.LEARNING -> "Спокойный темп и максимум поддержки: тьютор ведёт по шагам и объясняет, если непонятно."
    TaskMode.PRACTICE -> "Минимум подсказок: одна подсказка и одно объяснение за сессию. Проверь себя самостоятельно."
    TaskMode.EXAM -> "Режим экзамена: без помощи ИИ-тьютора. Проверка, эталон и разбор — только после сдачи ответа."
}

private fun taskAnswerPlaceholder(task: Task): String = when (task.answerFormat) {
    AnswerFormat.INTEGER -> "Например, 25 или −25"
    AnswerFormat.DECIMAL -> "Например, 16,12"
    AnswerFormat.TEXT -> "Введи ответ как в условии"
    else -> "Введи ответ"
}

private fun taskAnswerHelper(task: Task, mode: TaskMode): String {
    if (mode == TaskMode.EXAM) return "Без подсказок и объяснений. Проверка — после сдачи."
    if (task.taskType == TaskType.OPEN_RESPONSE) {
        return "Введи только итоговый ответ (число). Решение — в поле выше; оно сохранится в истории."
    }
    return when (task.answerFormat) {
        AnswerFormat.INTEGER -> "Введи целое число; если ответ отрицательный — добавь минус."
        AnswerFormat.DECIMAL -> "Можно ввести число с запятой или точкой, а также дробь."
        AnswerFormat.TEXT -> "Введи ответ в формате условия: число, последовательность цифр или корни через «;»."
        else -> ""
    }
}

@Composable
private fun ChoiceRow(
    choice: Choice,
    selected: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    val colors = ExamTheme.colors
    Surface(
        onClick = onClick,
        enabled = enabled,
        shape = RoundedCornerShape(Radii.md),
        color = if (selected) colors.primaryContainer else colors.surface,
        border = BorderStroke(if (selected) 2.dp else 1.dp, if (selected) colors.primary else colors.outlineVariant),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            RadioButton(selected = selected, onClick = null, enabled = enabled)
            Text(
                text = "${choice.key})",
                style = MaterialTheme.typography.titleSmall,
                color = if (selected) colors.onPrimaryContainer else colors.onSurface,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.width(8.dp))
            Box(Modifier.weight(1f)) {
                MathText(
                    text = choice.text,
                    style = MaterialTheme.typography.bodyLarge,
                    color = if (selected) colors.onPrimaryContainer else colors.onSurface,
                )
            }
        }
    }
}

@Composable
private fun AttemptResultCard(result: AttemptResult, answerFormat: AnswerFormat) {
    val colors = ExamTheme.colors
    val accent = if (result.isCorrect) colors.success else colors.error
    val criteria = result.criteria
    ExamCard(
        modifier = Modifier.fillMaxWidth(),
        borderColor = accent,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(
                imageVector = if (result.isCorrect) Icons.Rounded.CheckCircle else Icons.Rounded.ErrorOutline,
                contentDescription = null,
                tint = accent,
                modifier = Modifier.size(26.dp),
            )
            Spacer(Modifier.width(10.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    text = if (result.isCorrect) "Верно!" else "Пока неверно",
                    style = MaterialTheme.typography.titleLarge,
                    color = colors.onSurface,
                )
                Text(
                    text = result.feedback,
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                )
            }
        }
        if (!result.isCorrect && result.correctAnswer.isNotBlank()) {
            Spacer(Modifier.height(12.dp))
            NoticeBanner(
                text = "Правильный ответ: ${AnswerUtils.displayCorrectAnswer(result.correctAnswer, answerFormat)}",
                tone = NoticeTone.INFO,
            )
        }
        if (result.verification != null) {
            Spacer(Modifier.height(12.dp))
            VerificationDetails(verification = result.verification, showReferenceAnswer = false)
        }
        val mastery = result.topicMastery
        if (mastery != null) {
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = "Тема: ${mastery.title}",
                    style = MaterialTheme.typography.labelLarge,
                    color = colors.onSurface,
                    modifier = Modifier.weight(1f),
                )
                Text(
                    text = "${(mastery.mastery * 100).toInt()}%",
                    style = MaterialTheme.typography.labelLarge,
                    color = masteryStatusColor(mastery.status),
                )
            }
            Spacer(Modifier.height(6.dp))
            EtLinearProgress(progress = mastery.mastery.toFloat().coerceIn(0f, 1f), color = masteryStatusColor(mastery.status))
        }
        if (result.solution.isNotBlank()) {
            Spacer(Modifier.height(14.dp))
            Text(
                text = if (result.isCorrect) "ПРОВЕРЕННОЕ РЕШЕНИЕ" else "РАЗБОР",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
            )
            Spacer(Modifier.height(6.dp))
            MathText(
                text = result.solution,
                style = MaterialTheme.typography.bodyLarge,
                color = colors.onSurface,
            )
        }
        if (criteria != null && criteria.levels.isNotEmpty()) {
            Spacer(Modifier.height(14.dp))
            Text(
                text = "КРИТЕРИИ ОЦЕНИВАНИЯ",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
            )
            Spacer(Modifier.height(6.dp))
            criteria.levels.forEach { level ->
                Row(
                    modifier = Modifier.fillMaxWidth().padding(vertical = 3.dp),
                    verticalAlignment = Alignment.Top,
                ) {
                    Text(
                        text = "${level.score?.let { AnswerUtils.formatScore(it) } ?: "—"} б.",
                        style = MaterialTheme.typography.labelLarge,
                        color = colors.primary,
                        modifier = Modifier.width(44.dp),
                    )
                    Text(
                        text = level.text,
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        }
    }
}

@Composable
private fun masteryStatusColor(status: MasteryStatus): Color {
    val colors = ExamTheme.colors
    return when (status) {
        MasteryStatus.STRONG -> colors.success
        MasteryStatus.DEVELOPING -> colors.primary
        MasteryStatus.WEAK -> colors.warning
        else -> colors.muted
    }
}
