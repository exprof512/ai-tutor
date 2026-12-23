package ru.examtutor.feature.progress

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Insights
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.TrendingUp
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtIconButton
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.ProgressRing
import ru.examtutor.core.design.Radii
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SectionTitle
import ru.examtutor.core.design.Space
import ru.examtutor.core.design.StatTile
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.DynamicsPoint
import ru.examtutor.domain.model.ExamReadiness
import ru.examtutor.domain.model.MasteryStatus
import ru.examtutor.domain.model.ProgressSnapshot
import ru.examtutor.domain.model.RecentAttempt
import ru.examtutor.domain.model.TopicProgress
import ru.examtutor.domain.repository.ProgressRepository
import ru.examtutor.domain.util.AnswerUtils
import ru.examtutor.domain.util.DateText
import ru.examtutor.domain.util.ReadinessText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.FullScreenLoading
import ru.examtutor.feature.components.MainScaffold
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.navigation.MainTab
import javax.inject.Inject

data class ProgressUiState(
    val loading: Boolean = true,
    val refreshing: Boolean = false,
    val days: Int = 30,
    val snapshot: ProgressSnapshot? = null,
    val error: AppError? = null,
    val refreshError: AppError? = null,
)

@HiltViewModel
class ProgressViewModel @Inject constructor(
    private val repository: ProgressRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(ProgressUiState())
    val state: StateFlow<ProgressUiState> = _state.asStateFlow()
    private var loadingNow = false

    init {
        load(initial = true)
    }

    fun refresh() {
        load(initial = false)
    }

    fun setDays(days: Int) {
        if (days == _state.value.days || loadingNow) return
        _state.update { it.copy(days = days) }
        load(initial = _state.value.snapshot == null)
    }

    private fun load(initial: Boolean) {
        if (loadingNow) return
        loadingNow = true
        val days = _state.value.days
        _state.update {
            it.copy(
                loading = initial && it.snapshot == null,
                refreshing = !initial || it.snapshot != null,
                error = null,
                refreshError = null,
            )
        }
        viewModelScope.launch {
            val result = repository.progress(days)
            loadingNow = false
            when (result) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        loading = false,
                        refreshing = false,
                        snapshot = result.data,
                        error = null,
                        refreshError = null,
                    )
                }
                is AppResult.Failure -> _state.update {
                    if (it.snapshot == null) {
                        it.copy(loading = false, refreshing = false, error = result.error)
                    } else {
                        it.copy(loading = false, refreshing = false, refreshError = result.error)
                    }
                }
            }
        }
    }
}

@Composable
fun ProgressScreen(
    onTab: (MainTab) -> Unit,
    onOpenTask: (String) -> Unit,
    onOpenPlan: () -> Unit,
    onOpenCatalog: () -> Unit,
) {
    val vm: ProgressViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }

    MainScaffold(current = MainTab.PROGRESS, onSelect = onTab) { padding ->
        Box(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
            when {
                state.loading && state.snapshot == null -> FullScreenLoading(label = "Считаем прогресс…")
                state.error != null && state.snapshot == null -> AppErrorView(
                    error = state.error!!,
                    onRetry = vm::refresh,
                    title = "Не удалось загрузить прогресс",
                    modifier = Modifier.fillMaxSize(),
                )
                state.snapshot != null -> ProgressContent(
                    state = state,
                    snapshot = state.snapshot!!,
                    onRefresh = vm::refresh,
                    onDays = vm::setDays,
                    onOpenTask = onOpenTask,
                    onOpenPlan = onOpenPlan,
                    onOpenCatalog = onOpenCatalog,
                )
            }
        }
    }
}

@Composable
private fun ProgressContent(
    state: ProgressUiState,
    snapshot: ProgressSnapshot,
    onRefresh: () -> Unit,
    onDays: (Int) -> Unit,
    onOpenTask: (String) -> Unit,
    onOpenPlan: () -> Unit,
    onOpenCatalog: () -> Unit,
) {
    val colors = ExamTheme.colors
    val summary = snapshot.summary
    val readiness = snapshot.examReadiness

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(bottom = Space.x8),
        verticalArrangement = Arrangement.spacedBy(Space.x3),
    ) {
        item {
            ScreenHeader(
                title = "Прогресс",
                subtitle = "Видно, что уже получается и куда двигаться дальше.",
                trailing = {
                    EtIconButton(
                        icon = Icons.Rounded.Refresh,
                        contentDescription = "Обновить статистику",
                        onClick = onRefresh,
                        enabled = !state.refreshing,
                    )
                },
            )
        }
        if (state.refreshError != null) {
            item {
                AppInlineError(
                    error = state.refreshError,
                    onRetry = onRefresh,
                    modifier = Modifier.padding(horizontal = Space.x4),
                )
            }
        }

        item {
            Column(
                modifier = Modifier.padding(horizontal = Space.x4),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    StatTile(
                        icon = Icons.Rounded.CheckCircle,
                        label = "Решено заданий",
                        value = summary.tasksSolved.toString(),
                        modifier = Modifier.weight(1f),
                        accent = colors.success,
                    )
                    StatTile(
                        icon = Icons.Rounded.Insights,
                        label = "Точность",
                        value = AnswerUtils.formatPercent(summary.accuracyPercent),
                        modifier = Modifier.weight(1f),
                        accent = colors.primary,
                    )
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    StatTile(
                        icon = Icons.Rounded.TrendingUp,
                        label = "Попыток",
                        value = summary.attemptsCount.toString(),
                        modifier = Modifier.weight(1f),
                        accent = colors.accent,
                    )
                    StatTile(
                        icon = Icons.Rounded.Schedule,
                        label = "Минут за уроками",
                        value = summary.studyMinutes.toString(),
                        modifier = Modifier.weight(1f),
                        accent = colors.secondary,
                    )
                }
            }
        }

        item {
            ReadinessCard(readiness = readiness, modifier = Modifier.padding(horizontal = Space.x4))
        }

        item {
            Column(modifier = Modifier.padding(horizontal = Space.x4)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    SectionTitle(title = "Динамика", modifier = Modifier.weight(1f))
                    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        listOf(7, 30, 90).forEach { days ->
                            FilterPill(
                                text = "$days дн.",
                                selected = state.days == days,
                                onClick = { onDays(days) },
                            )
                        }
                    }
                }
                Spacer(Modifier.height(8.dp))
                DynamicsCard(points = snapshot.dynamics, days = state.days)
            }
        }

        if (snapshot.weakTopics.isNotEmpty()) {
            item {
                ExamCard(
                    modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
                    containerColor = colors.warningContainer,
                    borderColor = colors.warning.copy(alpha = 0.35f),
                ) {
                    Text(
                        text = "ЗОНЫ РОСТА",
                        style = MaterialTheme.typography.labelSmall,
                        color = colors.onWarningContainer,
                    )
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = snapshot.weakTopics.joinToString(" · ") { it.title },
                        style = MaterialTheme.typography.titleMedium,
                        color = colors.onWarningContainer,
                    )
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = "Начни с этих тем: в каталоге есть задания с подсказками и тьютором.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onWarningContainer,
                    )
                    Spacer(Modifier.height(8.dp))
                    SecondaryButton(
                        text = "Подобрать задания",
                        onClick = onOpenCatalog,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }

        item {
            Column(modifier = Modifier.padding(horizontal = Space.x4)) {
                SectionTitle(title = "Уровень по темам")
                Spacer(Modifier.height(8.dp))
                if (snapshot.topics.isEmpty()) {
                    ExamCard(modifier = Modifier.fillMaxWidth()) {
                        Text(
                            text = "Пока нет данных по темам. Пройди диагностику или реши первое задание — здесь появится карта знаний.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurfaceVariant,
                        )
                    }
                } else {
                    ExamCard(modifier = Modifier.fillMaxWidth()) {
                        snapshot.topics.forEachIndexed { index, topic ->
                            TopicProgressRow(topic = topic)
                            if (index != snapshot.topics.lastIndex) {
                                Spacer(Modifier.height(12.dp))
                            }
                        }
                    }
                }
            }
        }

        item {
            ExamCard(
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
            ) {
                Text(
                    text = "ПЛАН ПОДГОТОВКИ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(6.dp))
                val plan = snapshot.planProgress
                if (plan.totalItems > 0) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "Пройдено ${plan.completedItems} из ${plan.totalItems} шагов",
                            style = MaterialTheme.typography.titleMedium,
                            color = colors.onSurface,
                            modifier = Modifier.weight(1f),
                        )
                        Text(
                            text = "${plan.percent}%",
                            style = MaterialTheme.typography.titleMedium,
                            color = colors.primary,
                        )
                    }
                    Spacer(Modifier.height(8.dp))
                    EtLinearProgress(progress = plan.percent / 100f, contentDescription = "План выполнен на ${plan.percent} процентов")
                    Spacer(Modifier.height(10.dp))
                    PrimaryButton(
                        text = "Открыть план",
                        onClick = onOpenPlan,
                        modifier = Modifier.fillMaxWidth(),
                    )
                } else {
                    Text(
                        text = "План появится после диагностики. Она занимает около 15 минут и показывает, с каких тем начать.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                }
            }
        }

        item {
            Column(modifier = Modifier.padding(horizontal = Space.x4)) {
                SectionTitle(title = "Последние попытки")
                Spacer(Modifier.height(8.dp))
                if (snapshot.recentAttempts.isEmpty()) {
                    ExamCard(modifier = Modifier.fillMaxWidth()) {
                        Text(
                            text = "Здесь появятся твои последние ответы: что получилось, а что стоит разобрать.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurfaceVariant,
                        )
                    }
                } else {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        snapshot.recentAttempts.forEach { attempt ->
                            RecentAttemptRow(attempt = attempt, onClick = { onOpenTask(attempt.taskId) })
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ReadinessCard(readiness: ExamReadiness, modifier: Modifier = Modifier) {
    val colors = ExamTheme.colors
    val available = ReadinessText.isAvailable(readiness) && readiness.percent != null
    ExamCard(modifier = modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(
                    text = "ГОТОВНОСТЬ К ЭКЗАМЕНУ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = if (available) ReadinessText.levelLabel(readiness.level) else ReadinessText.headline(readiness),
                    style = MaterialTheme.typography.titleLarge,
                    color = colors.onSurface,
                )
            }
            if (available) {
                PillTag(
                    text = "ориентир",
                    containerColor = colors.primaryContainer,
                    contentColor = colors.onPrimaryContainer,
                )
            }
        }

        if (available) {
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                ProgressRing(
                    progress = (readiness.percent ?: 0) / 100f,
                    size = 112.dp,
                    strokeWidth = 9.dp,
                    contentDescription = "Готовность ${readiness.percent} процентов",
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(
                            text = "${readiness.percent}%",
                            style = MaterialTheme.typography.headlineMedium,
                            color = colors.onSurface,
                        )
                        Text(
                            text = "готовность",
                            style = MaterialTheme.typography.labelSmall,
                            color = colors.muted,
                        )
                    }
                }
                Spacer(Modifier.width(16.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        text = ReadinessText.levelDescription(readiness.level),
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurface,
                    )
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = "Надёжность оценки: ${confidenceLabel(readiness.confidence)}. ${ReadinessText.basis(readiness)}",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.onSurfaceVariant,
                    )
                }
            }
        } else {
            Spacer(Modifier.height(10.dp))
            Text(
                text = ReadinessText.basis(readiness),
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
            val missing = ReadinessText.missingItems(readiness)
            if (missing.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                missing.forEach { item ->
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(vertical = 3.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        Text(
                            text = "•",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.accent,
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = item,
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurface,
                        )
                    }
                }
            }
            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                EtLinearProgress(
                    progress = ReadinessText.attemptsProgress(readiness),
                    modifier = Modifier.weight(1f),
                    contentDescription = "Прогресс по попыткам",
                )
                EtLinearProgress(
                    progress = ReadinessText.topicsProgress(readiness),
                    modifier = Modifier.weight(1f),
                    color = colors.accent,
                    contentDescription = "Прогресс по темам",
                )
            }
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Попытки: ${readiness.dataPoints} из ${readiness.minDataPoints} · темы: ${readiness.topicsCovered} (минимум ${readiness.minTopics})",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
            )
        }
        Spacer(Modifier.height(10.dp))
        Text(
            text = ReadinessText.disclaimer(readiness),
            style = MaterialTheme.typography.bodySmall,
            color = colors.muted,
        )
    }
}

private fun confidenceLabel(value: String?): String = when (value) {
    "high" -> "высокая"
    "medium" -> "средняя"
    else -> "низкая"
}

@Composable
private fun DynamicsCard(points: List<DynamicsPoint>, days: Int) {
    val colors = ExamTheme.colors
    if (points.isEmpty()) {
        ExamCard(modifier = Modifier.fillMaxWidth()) {
            Text(
                text = "График появится после первых попыток. Реши задание или пройди диагностику — и здесь будет видна динамика.",
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
        }
        return
    }
    val lineColor = colors.primary
    val accent = colors.accent
    val guide = colors.outlineVariant
    val last = points.last()

    ExamCard(modifier = Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = "Точность по дням",
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
                modifier = Modifier.weight(1f),
            )
            Text(
                text = "сегодня ${AnswerUtils.formatPercent(last.accuracyPercent)}",
                style = MaterialTheme.typography.labelLarge,
                color = colors.primary,
                fontWeight = FontWeight.Bold,
            )
        }
        Spacer(Modifier.height(10.dp))
        val totalAttempts = points.sumOf { it.attempts }
        val totalCorrect = points.sumOf { it.correct }
        Text(
            text = "За $days дн.: $totalAttempts ${ReadinessText.plural(totalAttempts, "попытка", "попытки", "попыток")}, верных $totalCorrect",
            style = MaterialTheme.typography.labelSmall,
            color = colors.muted,
        )
        Spacer(Modifier.height(8.dp))
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .height(150.dp)
                .semantics {
                    contentDescription = "График точности: ${points.joinToString { "${it.date}: ${it.accuracyPercent} процентов" }}"
                },
        ) {
            val left = 8.dp.toPx()
            val right = size.width - 8.dp.toPx()
            val top = 10.dp.toPx()
            val bottom = size.height - 16.dp.toPx()
            val w = (right - left).coerceAtLeast(1f)
            val h = (bottom - top).coerceAtLeast(1f)

            listOf(0f, 0.5f, 1f).forEach { fraction ->
                val y = bottom - h * fraction
                drawLine(color = guide, start = Offset(left, y), end = Offset(right, y), strokeWidth = 1.dp.toPx())
            }
            if (points.size == 1) {
                val p = Offset(left + w / 2f, bottom - h * (points[0].accuracyPercent / 100.0).toFloat())
                drawCircle(color = lineColor, radius = 6.dp.toPx(), center = p)
                drawCircle(color = Color.White, radius = 2.dp.toPx(), center = p)
            } else {
                val path = Path()
                points.forEachIndexed { index, point ->
                    val x = left + w * index / (points.size - 1).toFloat()
                    val y = bottom - h * (point.accuracyPercent / 100.0).toFloat()
                    if (index == 0) path.moveTo(x, y) else path.lineTo(x, y)
                }
                drawPath(path = path, color = lineColor, style = Stroke(width = 3.dp.toPx(), cap = StrokeCap.Round))
                points.forEachIndexed { index, point ->
                    val x = left + w * index / (points.size - 1).toFloat()
                    val y = bottom - h * (point.accuracyPercent / 100.0).toFloat()
                    drawCircle(color = if (index == points.lastIndex) accent else lineColor, radius = 4.dp.toPx(), center = Offset(x, y))
                }
            }
        }
        Row(modifier = Modifier.fillMaxWidth()) {
            Text(
                text = DateText.formatDayMonthShort(points.first().date),
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
            )
            Spacer(Modifier.weight(1f))
            if (points.size > 1) {
                Text(
                    text = DateText.formatDayMonthShort(points.last().date),
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
            }
        }
    }
}

@Composable
private fun TopicProgressRow(topic: TopicProgress) {
    val colors = ExamTheme.colors
    val accent = when (topic.status) {
        MasteryStatus.STRONG -> colors.success
        MasteryStatus.DEVELOPING -> colors.primary
        MasteryStatus.WEAK -> colors.warning
        else -> colors.muted
    }
    Column(Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = topic.title,
                style = MaterialTheme.typography.titleSmall,
                color = colors.onSurface,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(8.dp))
            Text(
                text = "${topic.masteryPercent}%",
                style = MaterialTheme.typography.titleSmall,
                color = accent,
                fontWeight = FontWeight.Bold,
            )
        }
        Spacer(Modifier.height(5.dp))
        EtLinearProgress(
            progress = (topic.masteryPercent / 100f).coerceIn(0f, 1f),
            color = accent,
            contentDescription = "${topic.title}: освоено ${topic.masteryPercent} процентов",
        )
        Spacer(Modifier.height(4.dp))
        Text(
            text = "${topic.status.label} · попыток ${topic.attempts}, верно ${topic.correct}",
            style = MaterialTheme.typography.labelSmall,
            color = colors.muted,
        )
    }
}

@Composable
private fun RecentAttemptRow(attempt: RecentAttempt, onClick: () -> Unit) {
    val colors = ExamTheme.colors
    Surface(
        onClick = onClick,
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(Radii.md),
        color = colors.surface,
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = if (attempt.isCorrect) Icons.Rounded.CheckCircle else Icons.Rounded.Close,
                contentDescription = if (attempt.isCorrect) "Верно" else "Неверно",
                tint = if (attempt.isCorrect) colors.success else colors.error,
                modifier = Modifier.size(22.dp),
            )
            Spacer(Modifier.width(10.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    text = attempt.taskStatementPreview.ifBlank { "Задание" },
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurface,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                Spacer(Modifier.height(2.dp))
                val date = DateText.parseIsoDate(attempt.createdAt)?.let { DateText.formatDateShort(it) }
                Text(
                    text = listOfNotNull(attempt.topicTitle.takeIf { it.isNotBlank() }, date, attempt.mode.label).joinToString(" · "),
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}
