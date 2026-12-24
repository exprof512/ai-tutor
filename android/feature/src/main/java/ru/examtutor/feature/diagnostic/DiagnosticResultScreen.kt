package ru.examtutor.feature.diagnostic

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
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.TrendingUp
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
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
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.ProgressRing
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SectionTitle
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.CriticalGap
import ru.examtutor.domain.model.DiagnosticGap
import ru.examtutor.domain.model.DiagnosticResult
import ru.examtutor.domain.model.DiagnosticSkillMastery
import ru.examtutor.domain.model.DiagnosticText
import ru.examtutor.domain.model.MasteryStatus
import ru.examtutor.domain.model.RecommendedTopic
import ru.examtutor.domain.model.TopicMastery
import ru.examtutor.domain.repository.DiagnosticRepository
import ru.examtutor.domain.util.AnswerUtils
import ru.examtutor.domain.util.ReadinessText
import ru.examtutor.domain.util.TaskLabels
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.FullScreenLoading
import javax.inject.Inject

data class DiagnosticResultState(
    val loading: Boolean = true,
    val result: DiagnosticResult? = null,
    val error: AppError? = null,
    val fromCache: Boolean = false,
)

@HiltViewModel
class DiagnosticResultViewModel @Inject constructor(
    private val repository: DiagnosticRepository,
    private val cache: DiagnosticResultCache,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    private val sessionId: String = savedStateHandle.get<String>("sessionId").orEmpty()
    private val _state = MutableStateFlow(DiagnosticResultState(loading = false))
    val state: StateFlow<DiagnosticResultState> = _state.asStateFlow()

    init {
        val cached = runCatching { cache.get(sessionId) }.getOrNull()
        if (cached != null) {
            _state.value = DiagnosticResultState(loading = false, result = cached, fromCache = true)
        } else {
            load()
        }
    }

    fun load() {
        if (sessionId.isBlank()) {
            _state.update { it.copy(loading = false, error = AppError.Unexpected("Не указана сессия диагностики")) }
            return
        }
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            when (val result = repository.result(sessionId)) {
                is AppResult.Success -> {
                    cache.put(result.data)
                    _state.update { it.copy(loading = false, result = result.data, error = null, fromCache = false) }
                }
                is AppResult.Failure -> _state.update { it.copy(loading = false, error = result.error) }
            }
        }
    }
}

@Composable
fun DiagnosticResultScreen(
    onHome: () -> Unit,
    onOpenPlan: () -> Unit,
    onOpenCatalog: () -> Unit,
    onContinueDiagnostic: (String) -> Unit,
) {
    val vm: DiagnosticResultViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .windowInsetsPadding(WindowInsets.systemBars),
    ) {
        EtTopBar(title = "Результат диагностики", onBack = onHome)
        when {
            state.loading -> FullScreenLoading(Modifier.weight(1f), label = "Считаем результат…")
            state.error != null && state.result == null -> {
                val error = state.error!!
                val notCompleted = error is AppError.Api && error.code == "diagnostic_not_completed"
                Column(
                    modifier = Modifier.weight(1f).padding(horizontal = Space.x4),
                    verticalArrangement = Arrangement.Center,
                ) {
                    AppErrorView(
                        error = error,
                        onRetry = if (notCompleted) null else vm::load,
                        title = if (notCompleted) "Диагностика ещё не завершена" else "Не удалось загрузить результат",
                        secondaryLabel = if (notCompleted) "Продолжить диагностику" else "На главную",
                        onSecondary = if (notCompleted) {
                            { onContinueDiagnostic(state.result?.sessionId ?: "") }
                        } else {
                            onHome
                        },
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (notCompleted) {
                        Spacer(Modifier.height(Space.x3))
                        PrimaryButton(text = "На главную", onClick = onHome, modifier = Modifier.fillMaxWidth())
                    }
                }
            }
            state.result != null -> DiagnosticResultContent(
                result = state.result!!,
                onHome = onHome,
                onOpenPlan = onOpenPlan,
                onOpenCatalog = onOpenCatalog,
                modifier = Modifier.weight(1f),
            )
            else -> FullScreenLoading(Modifier.weight(1f))
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DiagnosticResultContent(
    result: DiagnosticResult,
    onHome: () -> Unit,
    onOpenPlan: () -> Unit,
    onOpenCatalog: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    val strengths = result.strengths.ifEmpty { result.topics.filter { it.status == MasteryStatus.STRONG } }
    val weaknesses = result.weaknesses.ifEmpty { result.topics.filter { it.status == MasteryStatus.WEAK } }
    val gaps = result.gaps
    val levelTitle = when (result.readinessLevel) {
        "high" -> "Высокий уровень"
        "medium" -> "Средний уровень"
        "low" -> "Начальный уровень"
        else -> "Предварительный ориентир"
    }
    val confidenceText = when (result.confidence) {
        "low" -> "низкая"
        "medium" -> "средняя"
        "high" -> "высокая"
        else -> null
    }
    val confidenceShown = result.confidenceLabel?.takeIf { it.isNotBlank() } ?: confidenceText

    Column(modifier = modifier.fillMaxSize()) {
        Column(
            modifier = Modifier
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = Space.x4),
        ) {
            Spacer(Modifier.height(Space.x2))
            Text(
                text = "ДИАГНОСТИКА ЗАВЕРШЕНА",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
                letterSpacing = (0.8).sp,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Вот с чего начнём",
                style = MaterialTheme.typography.headlineLarge,
                color = colors.onSurface,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Предварительный ориентир по итогам диагностики. Это не прогноз балла на экзамене — только основа для плана.",
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
            Spacer(Modifier.height(Space.x4))

            // Hero readiness card
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(24.dp))
                    .background(Brush.linearGradient(listOf(colors.heroStart, colors.heroEnd))),
            ) {
                Column(Modifier.padding(20.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        ProgressRing(
                            progress = result.readinessPercent.coerceIn(0, 100) / 100f,
                            size = 116.dp,
                            strokeWidth = 10.dp,
                            color = colors.heroSpark,
                            trackColor = Color.White.copy(alpha = 0.2f),
                            contentDescription = "Ориентир готовности ${result.readinessPercent}%",
                        ) {
                            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                Text(
                                    text = "${result.readinessPercent}%",
                                    style = MaterialTheme.typography.headlineMedium,
                                    color = colors.heroOn,
                                    fontWeight = FontWeight.Bold,
                                )
                                Text("ориентир", style = MaterialTheme.typography.labelSmall, color = colors.heroOnMuted)
                            }
                        }
                        Spacer(Modifier.width(16.dp))
                        Column(Modifier.weight(1f)) {
                            PillTag(
                                text = "предварительный ориентир",
                                containerColor = Color.White.copy(alpha = 0.16f),
                                contentColor = colors.heroOn,
                            )
                            Spacer(Modifier.height(10.dp))
                            Text(
                                text = levelTitle,
                                style = MaterialTheme.typography.titleLarge,
                                color = colors.heroOn,
                                fontWeight = FontWeight.Bold,
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(
                                text = "Верно ${result.correctCount} из ${result.answeredCount} ${ReadinessText.plural(result.answeredCount, "ответа", "ответов", "ответов")}",
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.heroOnMuted,
                            )
                            if (confidenceShown != null) {
                                Text(
                                    text = "Уверенность оценки: $confidenceShown",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = colors.heroOnMuted,
                                )
                            }
                        }
                    }
                    Spacer(Modifier.height(14.dp))
                    Box(Modifier.fillMaxWidth().height(1.dp).background(Color.White.copy(alpha = 0.16f)))
                    Spacer(Modifier.height(10.dp))
                    Text(
                        text = "Это ориентир по итогам диагностики, а не экзаменационный балл. Полноценная готовность появится в «Прогрессе» после практики.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.heroOnMuted,
                    )
                }
            }

            DiagnosticText.stopReason(result.stopReason)?.let { reason ->
                Spacer(Modifier.height(Space.x4))
                NoticeBanner(text = reason, tone = NoticeTone.INFO)
            }

            if (result.summary.isNotBlank()) {
                Spacer(Modifier.height(Space.x4))
                ExamCard(modifier = Modifier.fillMaxWidth()) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.TrendingUp, contentDescription = null, tint = colors.primary, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("Что показала диагностика", style = MaterialTheme.typography.titleSmall, color = colors.onSurface)
                    }
                    Spacer(Modifier.height(8.dp))
                    Text(result.summary, style = MaterialTheme.typography.bodyLarge, color = colors.onSurface)
                    if (result.basis.isNotBlank()) {
                        Spacer(Modifier.height(10.dp))
                        Surface(
                            modifier = Modifier.fillMaxWidth(),
                            shape = RoundedCornerShape(14.dp),
                            color = colors.surfaceVariant,
                        ) {
                            Text(
                                text = result.basis,
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurfaceVariant,
                                modifier = Modifier.padding(12.dp),
                            )
                        }
                    }
                }
            }

            if (strengths.isNotEmpty()) {
                Spacer(Modifier.height(Space.x6))
                SectionTitle(title = "Сильные темы", overline = "На что можно опереться")
                Spacer(Modifier.height(Space.x3))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    strengths.forEach { topic ->
                        Surface(
                            shape = RoundedCornerShape(999.dp),
                            color = colors.successContainer,
                            contentColor = colors.onSuccessContainer,
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Icon(Icons.Rounded.CheckCircle, contentDescription = null, modifier = Modifier.size(16.dp))
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    text = "${topic.title} · ${(topic.mastery * 100).toInt()}%",
                                    style = MaterialTheme.typography.labelLarge,
                                    color = colors.onSuccessContainer,
                                )
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(Space.x6))
            SectionTitle(title = "Зоны роста", overline = "С этого начнём")
            Spacer(Modifier.height(Space.x3))
            if (gaps.isEmpty() && weaknesses.isEmpty()) {
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(20.dp),
                    color = colors.successContainer,
                ) {
                    Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.CheckCircle, contentDescription = null, tint = colors.onSuccessContainer, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(8.dp))
                        Text(
                            "Явных пробелов не нашлось. Будем закреплять результат и двигаться по плану.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSuccessContainer,
                        )
                    }
                }
            } else {
                if (gaps.isNotEmpty()) {
                    gaps.forEach { gap ->
                        GapCard(gap)
                        Spacer(Modifier.height(Space.x2))
                    }
                } else {
                    weaknesses.forEach { weak ->
                        GapCard(
                            DiagnosticGap(
                                topicId = weak.topicId,
                                title = weak.title,
                                mastery = weak.mastery,
                                errorTypes = emptyList(),
                                recommendation = "Повторить тему и решить 2–3 задания с тьютором.",
                            ),
                        )
                        Spacer(Modifier.height(Space.x2))
                    }
                }
            }

            if (result.topics.isNotEmpty()) {
                Spacer(Modifier.height(Space.x6))
                SectionTitle(title = "Темы диагностики", overline = "Карта знаний")
                Spacer(Modifier.height(Space.x3))
                ExamCard(modifier = Modifier.fillMaxWidth(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp)) {
                    result.topics.forEachIndexed { index, topic ->
                        ResultTopicRow(topic, index != 0)
                    }
                }
            }

            if (result.criticalGaps.isNotEmpty()) {
                Spacer(Modifier.height(Space.x6))
                SectionTitle(title = "Критические пробелы", overline = "Навыки, без которых сложно двигаться дальше")
                Spacer(Modifier.height(Space.x3))
                result.criticalGaps.forEach { gap ->
                    CriticalGapResultCard(gap)
                    Spacer(Modifier.height(Space.x2))
                }
            }

            if (result.recommendedTopicOrder.isNotEmpty()) {
                Spacer(Modifier.height(Space.x6))
                SectionTitle(title = "Рекомендуемый порядок тем", overline = "С чего начать и что дальше")
                Spacer(Modifier.height(Space.x3))
                ExamCard(modifier = Modifier.fillMaxWidth()) {
                    result.recommendedTopicOrder.forEachIndexed { index, topic ->
                        if (index > 0) Spacer(Modifier.height(10.dp))
                        Row(verticalAlignment = Alignment.Top) {
                            Text(
                                text = "${index + 1}.",
                                style = MaterialTheme.typography.labelLarge,
                                color = colors.primary,
                                modifier = Modifier.width(24.dp),
                            )
                            Column(Modifier.weight(1f)) {
                                Text(text = topic.title, style = MaterialTheme.typography.bodyLarge, color = colors.onSurface)
                                Text(
                                    text = buildString {
                                        append("освоено ${topic.masteryPercent}%")
                                        if (topic.estimatedMinutes > 0) append(" · примерно ${topic.estimatedMinutes} мин")
                                    },
                                    style = MaterialTheme.typography.bodySmall,
                                    color = colors.onSurfaceVariant,
                                )
                            }
                        }
                    }
                }
            }

            if (result.recommendedSessionsPerWeek != null || result.skills.isNotEmpty()) {
                Spacer(Modifier.height(Space.x6))
                SectionTitle(title = "Навыки", overline = "Точечная оценка")
                Spacer(Modifier.height(Space.x3))
                result.recommendedSessionsPerWeek?.let { sessions ->
                    NoticeBanner(
                        text = "Рекомендуемый темп: $sessions ${ReadinessText.plural(sessions, "занятие", "занятия", "занятий")} в неделю. Это ориентир, а не жёсткий график.",
                        tone = NoticeTone.INFO,
                    )
                    Spacer(Modifier.height(Space.x3))
                }
                result.skills.forEach { skill ->
                    SkillResultRow(skill)
                    Spacer(Modifier.height(Space.x2))
                }
            }

            Spacer(Modifier.height(Space.x6))
            Text(
                text = "План уже собран по результатам диагностики. Его можно пересчитать в любой момент в разделе «План».",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
            Spacer(Modifier.height(Space.x4))
        }

        Surface(color = colors.bg, modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .padding(horizontal = Space.x4)
                    .padding(top = Space.x2, bottom = Space.x3),
            ) {
                PrimaryButton(
                    text = "Открыть план",
                    onClick = onOpenPlan,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(Space.x1))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SecondaryButton(text = "К заданиям", onClick = onOpenCatalog, modifier = Modifier.weight(1f))
                    SecondaryButton(text = "На главную", onClick = onHome, modifier = Modifier.weight(1f))
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun GapCard(gap: DiagnosticGap) {
    val colors = ExamTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = colors.surface,
        border = androidx.compose.foundation.BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier.size(32.dp).clip(CircleShape).background(colors.accentContainer),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.ErrorOutline, contentDescription = null, tint = colors.onAccentContainer, modifier = Modifier.size(18.dp))
                }
                Spacer(Modifier.width(10.dp))
                Text(
                    text = gap.title,
                    style = MaterialTheme.typography.titleSmall,
                    color = colors.onSurface,
                    modifier = Modifier.weight(1f),
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = "${(gap.mastery * 100).toInt()}%",
                    style = MaterialTheme.typography.titleSmall,
                    color = colors.accent,
                )
            }
            Spacer(Modifier.height(10.dp))
            EtLinearProgress(progress = gap.mastery.toFloat().coerceIn(0f, 1f), color = colors.accent, height = 6.dp)
            if (gap.errorTypes.isNotEmpty()) {
                Spacer(Modifier.height(10.dp))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    gap.errorTypes.mapNotNull { TaskLabels.errorTypeLabel(it) }.forEach { label ->
                        PillTag(
                            text = label,
                            containerColor = colors.accentContainer,
                            contentColor = colors.onAccentContainer,
                        )
                    }
                }
            }
            if (gap.recommendation.isNotBlank()) {
                Spacer(Modifier.height(10.dp))
                Text(
                    text = gap.recommendation,
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun ResultTopicRow(topic: TopicMastery, dividerAbove: Boolean) {
    val colors = ExamTheme.colors
    val statusColor = when (topic.status) {
        MasteryStatus.STRONG -> colors.success
        MasteryStatus.DEVELOPING -> colors.primary
        MasteryStatus.WEAK -> colors.accent
        else -> colors.outline
    }
    val statusContainer = when (topic.status) {
        MasteryStatus.STRONG -> colors.successContainer
        MasteryStatus.DEVELOPING -> colors.primaryContainer
        MasteryStatus.WEAK -> colors.accentContainer
        else -> colors.surfaceVariant
    }
    val statusContent = when (topic.status) {
        MasteryStatus.STRONG -> colors.onSuccessContainer
        MasteryStatus.DEVELOPING -> colors.onPrimaryContainer
        MasteryStatus.WEAK -> colors.onAccentContainer
        else -> colors.onSurfaceVariant
    }
    Column {
        if (dividerAbove) {
            Spacer(Modifier.height(12.dp))
            Box(Modifier.fillMaxWidth().height(1.dp).background(colors.outlineVariant))
            Spacer(Modifier.height(12.dp))
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = topic.title,
                style = MaterialTheme.typography.titleSmall,
                color = colors.onSurface,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(8.dp))
            PillTag(text = topic.status.label, containerColor = statusContainer, contentColor = statusContent)
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = "Освоено по текущим ответам: ${(topic.mastery * 100).toInt()}%",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
                modifier = Modifier.weight(1f),
            )
        }
        Spacer(Modifier.height(6.dp))
        EtLinearProgress(progress = topic.mastery.toFloat().coerceIn(0f, 1f), color = statusColor, height = 6.dp)
        if (topic.attempts > 0) {
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Верно ${topic.correct} из ${topic.attempts} ${ReadinessText.plural(topic.attempts, "попытки", "попыток", "попыток")}",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
    }
}

@Composable
private fun CriticalGapResultCard(gap: CriticalGap) {
    val colors = ExamTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = colors.surface,
        border = androidx.compose.foundation.BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(
                        text = gap.title,
                        style = MaterialTheme.typography.titleSmall,
                        color = colors.onSurface,
                    )
                    if (gap.topicTitle.isNotBlank()) {
                        Text(
                            text = "Тема: ${gap.topicTitle}",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.onSurfaceVariant,
                        )
                    }
                }
                Spacer(Modifier.width(8.dp))
                PillTag(
                    text = "освоено ${(gap.mastery * 100).toInt()}%",
                    containerColor = colors.accentContainer,
                    contentColor = colors.onAccentContainer,
                )
            }
            Spacer(Modifier.height(8.dp))
            EtLinearProgress(progress = gap.mastery.toFloat().coerceIn(0f, 1f), color = colors.accent, height = 6.dp)
            Spacer(Modifier.height(8.dp))
            Text(
                text = DiagnosticText.gapRecommendation(gap),
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
            if (gap.confidence > 0) {
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "Уверенность оценки навыка: ${(gap.confidence * 100).toInt()}%",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.muted,
                )
            }
        }
    }
}

@Composable
private fun SkillResultRow(skill: DiagnosticSkillMastery) {
    val colors = ExamTheme.colors
    val (container, content) = when (skill.status) {
        "strong" -> colors.successContainer to colors.onSuccessContainer
        "developing" -> colors.primaryContainer to colors.onPrimaryContainer
        "weak" -> colors.accentContainer to colors.onAccentContainer
        else -> colors.surfaceVariant to colors.onSurfaceVariant
    }
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(18.dp),
        color = colors.surface,
        border = androidx.compose.foundation.BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(Modifier.padding(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(text = skill.title.ifBlank { skill.skillCode }, style = MaterialTheme.typography.titleSmall, color = colors.onSurface)
                    if (skill.topicTitle.isNotBlank()) {
                        Text(text = skill.topicTitle, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                    }
                }
                Spacer(Modifier.width(8.dp))
                PillTag(
                    text = "${skill.masteryPercent}% · ${skill.statusLabel}",
                    containerColor = container,
                    contentColor = content,
                )
            }
            Spacer(Modifier.height(6.dp))
            EtLinearProgress(
                progress = skill.mastery.toFloat().coerceIn(0f, 1f),
                color = when (skill.status) {
                    "strong" -> colors.success
                    "developing" -> colors.primary
                    "weak" -> colors.accent
                    else -> colors.muted
                },
                height = 6.dp,
            )
            Spacer(Modifier.height(4.dp))
            Text(
                text = "Уверенность оценки: ${skill.confidencePercent}% · попыток: ${skill.attempts}" +
                    if (skill.isPrerequisite) " · базовый навык" else "",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
    }
}
