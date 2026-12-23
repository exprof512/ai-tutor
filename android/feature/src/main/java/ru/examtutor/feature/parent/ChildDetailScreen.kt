package ru.examtutor.feature.parent

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Insights
import androidx.compose.material.icons.rounded.LocalFireDepartment
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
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
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtIconButton
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SectionTitle
import ru.examtutor.core.design.Space
import ru.examtutor.core.design.StatTile
import ru.examtutor.core.math.MathText
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ChildDiagnosticItem
import ru.examtutor.domain.model.ChildOverview
import ru.examtutor.domain.model.ChildReport
import ru.examtutor.domain.model.CriticalGap
import ru.examtutor.domain.model.DiagnosticResult
import ru.examtutor.domain.model.DiagnosticText
import ru.examtutor.domain.model.HistoryFilter
import ru.examtutor.domain.model.HistoryItem
import ru.examtutor.domain.model.HistoryType
import ru.examtutor.domain.model.MistakeItem
import ru.examtutor.domain.model.PlanItemStatus
import ru.examtutor.domain.model.StudyPlan
import ru.examtutor.domain.model.TopicProgress
import ru.examtutor.domain.repository.FamilyRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.domain.util.TaskLabels
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.FullScreenLoading
import ru.examtutor.feature.components.StatusPill
import ru.examtutor.feature.components.StatusTone
import ru.examtutor.feature.components.historyTypeIcon
import ru.examtutor.feature.components.historyTypeTone
import javax.inject.Inject

enum class ChildTab(val key: String, val label: String) {
    OVERVIEW("overview", "Обзор"),
    HISTORY("history", "История"),
    DIAGNOSTICS("diagnostics", "Диагностика"),
    PLAN("plan", "План"),
    MISTAKES("mistakes", "Ошибки"),
    REPORT("report", "Отчёт");

    companion object {
        fun fromKey(value: String?): ChildTab = entries.firstOrNull { it.key == value } ?: OVERVIEW
    }
}

data class ChildDetailUiState(
    val studentId: String = "",
    val tab: ChildTab = ChildTab.OVERVIEW,
    val name: String = "",
    val email: String = "",
    // Overview
    val overview: ChildOverview? = null,
    val overviewLoading: Boolean = true,
    val overviewError: AppError? = null,
    // History
    val history: List<HistoryItem> = emptyList(),
    val historyTotal: Int = 0,
    val historyLimited: Boolean = false,
    val historyDays: Int? = null,
    val historyHasMore: Boolean = false,
    val historyLoading: Boolean = false,
    val historyLoaded: Boolean = false,
    val historyError: AppError? = null,
    val historyType: HistoryType? = null,
    val historySearchInput: String = "",
    val historyAppliedSearch: String = "",
    // Diagnostics
    val diagnostics: List<ChildDiagnosticItem> = emptyList(),
    val diagnosticsLoading: Boolean = false,
    val diagnosticsLoaded: Boolean = false,
    val diagnosticsError: AppError? = null,
    val openDiagnosticId: String? = null,
    val diagnosticDetail: DiagnosticResult? = null,
    val diagnosticDetailLoadingFor: String? = null,
    val diagnosticDetailError: AppError? = null,
    // Plan
    val plan: StudyPlan? = null,
    val planLoading: Boolean = false,
    val planLoaded: Boolean = false,
    val planError: AppError? = null,
    // Mistakes
    val mistakes: List<MistakeItem> = emptyList(),
    val mistakesLoading: Boolean = false,
    val mistakesLoaded: Boolean = false,
    val mistakesError: AppError? = null,
    // Report
    val report: ChildReport? = null,
    val reportDays: Int = 30,
    val reportLoading: Boolean = false,
    val reportLoaded: Boolean = false,
    val reportError: AppError? = null,
)

@HiltViewModel
class ChildDetailViewModel @Inject constructor(
    private val repository: FamilyRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    private val studentId: String = savedStateHandle.get<String>("studentId").orEmpty()
    private val _state = MutableStateFlow(
        ChildDetailUiState(
            studentId = studentId,
            tab = ChildTab.fromKey(savedStateHandle.get<String>("tab")),
        ),
    )
    val state: StateFlow<ChildDetailUiState> = _state.asStateFlow()

    init {
        loadOverview()
        loadTab(_state.value.tab)
    }

    fun loadOverview() {
        if (studentId.isBlank()) {
            _state.update { it.copy(overviewLoading = false, overviewError = AppError.Unexpected("studentId")) }
            return
        }
        _state.update { it.copy(overviewLoading = true, overviewError = null) }
        viewModelScope.launch {
            when (val result = repository.childOverview(studentId)) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        overview = result.data,
                        overviewLoading = false,
                        overviewError = null,
                        name = result.data.name.ifBlank { it.name },
                        email = result.data.email.ifBlank { it.email },
                    )
                }
                is AppResult.Failure -> _state.update { it.copy(overviewLoading = false, overviewError = result.error) }
            }
        }
    }

    fun setTab(tab: ChildTab) {
        _state.update { it.copy(tab = tab) }
        loadTab(tab)
    }

    fun refresh() {
        loadOverview()
        loadTab(_state.value.tab, force = true)
    }

    private fun loadTab(tab: ChildTab, force: Boolean = false) {
        when (tab) {
            ChildTab.OVERVIEW -> if (force || (_state.value.overview == null && !_state.value.overviewLoading)) loadOverview()
            ChildTab.HISTORY -> if (force || (!_state.value.historyLoaded && !_state.value.historyLoading)) loadHistory()
            ChildTab.DIAGNOSTICS -> if (force || (!_state.value.diagnosticsLoaded && !_state.value.diagnosticsLoading)) loadDiagnostics()
            ChildTab.PLAN -> if (force || (!_state.value.planLoaded && !_state.value.planLoading)) loadPlan()
            ChildTab.MISTAKES -> if (force || (!_state.value.mistakesLoaded && !_state.value.mistakesLoading)) loadMistakes()
            ChildTab.REPORT -> if (force || (!_state.value.reportLoaded && !_state.value.reportLoading)) loadReport()
        }
    }

    private fun loadHistory(reset: Boolean = true) {
        if (studentId.isBlank()) return
        val current = _state.value
        if (!reset && (current.historyLoading || !current.historyHasMore)) return
        _state.update {
            it.copy(
                historyLoading = true,
                historyError = null,
                history = if (reset) emptyList() else it.history,
            )
        }
        viewModelScope.launch {
            val filter = HistoryFilter(
                type = current.historyType,
                search = current.historyAppliedSearch,
                limit = 20,
                offset = if (reset) 0 else current.history.size,
            )
            when (val result = repository.childHistory(studentId, filter)) {
                is AppResult.Success -> _state.update { state ->
                    val combined = if (reset) result.data.items else (state.history + result.data.items).distinctBy { it.type.apiValue + it.id }
                    state.copy(
                        historyLoading = false,
                        historyLoaded = true,
                        historyError = null,
                        history = combined,
                        historyTotal = result.data.total,
                        historyLimited = result.data.historyLimited,
                        historyDays = result.data.historyDays,
                        historyHasMore = combined.size < result.data.total,
                    )
                }
                is AppResult.Failure -> _state.update { state ->
                    state.copy(
                        historyLoading = false,
                        historyLoaded = true,
                        historyError = result.error,
                        history = if (reset) emptyList() else state.history,
                    )
                }
            }
        }
    }

    fun setHistoryType(type: HistoryType?) {
        if (_state.value.historyType == type) return
        _state.update { it.copy(historyType = type, historyLoaded = false) }
        loadHistory(reset = true)
    }

    fun onHistorySearchChange(value: String) = _state.update { it.copy(historySearchInput = value.take(120)) }

    fun applyHistorySearch() {
        val value = _state.value.historySearchInput.trim()
        if (value == _state.value.historyAppliedSearch) return
        _state.update { it.copy(historyAppliedSearch = value, historyLoaded = false) }
        loadHistory(reset = true)
    }

    fun clearHistorySearch() {
        if (_state.value.historySearchInput.isEmpty() && _state.value.historyAppliedSearch.isEmpty()) return
        _state.update { it.copy(historySearchInput = "", historyAppliedSearch = "", historyLoaded = false) }
        loadHistory(reset = true)
    }

    fun loadMoreHistory() {
        loadHistory(reset = false)
    }

    private fun loadDiagnostics() {
        if (studentId.isBlank()) return
        _state.update { it.copy(diagnosticsLoading = true, diagnosticsError = null) }
        viewModelScope.launch {
            when (val result = repository.childDiagnostics(studentId)) {
                is AppResult.Success -> _state.update {
                    it.copy(diagnostics = result.data, diagnosticsLoading = false, diagnosticsLoaded = true, diagnosticsError = null)
                }
                is AppResult.Failure -> _state.update {
                    it.copy(diagnosticsLoading = false, diagnosticsLoaded = true, diagnosticsError = result.error)
                }
            }
        }
    }

    fun openDiagnostic(sessionId: String) {
        if (studentId.isBlank() || sessionId.isBlank()) return
        _state.update {
            it.copy(
                openDiagnosticId = sessionId,
                diagnosticDetail = null,
                diagnosticDetailLoadingFor = sessionId,
                diagnosticDetailError = null,
            )
        }
        viewModelScope.launch {
            when (val result = repository.childDiagnostic(studentId, sessionId)) {
                is AppResult.Success -> _state.update {
                    if (it.openDiagnosticId != sessionId) it
                    else it.copy(diagnosticDetail = result.data, diagnosticDetailLoadingFor = null, diagnosticDetailError = null)
                }
                is AppResult.Failure -> _state.update {
                    if (it.openDiagnosticId != sessionId) it
                    else it.copy(diagnosticDetailLoadingFor = null, diagnosticDetailError = result.error)
                }
            }
        }
    }

    fun closeDiagnostic() {
        _state.update { it.copy(openDiagnosticId = null, diagnosticDetail = null, diagnosticDetailLoadingFor = null, diagnosticDetailError = null) }
    }

    fun retryDiagnostic() {
        _state.value.openDiagnosticId?.let { openDiagnostic(it) }
    }

    private fun loadPlan() {
        if (studentId.isBlank()) return
        _state.update { it.copy(planLoading = true, planError = null) }
        viewModelScope.launch {
            when (val result = repository.childPlan(studentId)) {
                is AppResult.Success -> _state.update { it.copy(plan = result.data, planLoading = false, planLoaded = true, planError = null) }
                is AppResult.Failure -> _state.update { it.copy(planLoading = false, planLoaded = true, planError = result.error) }
            }
        }
    }

    private fun loadMistakes() {
        if (studentId.isBlank()) return
        _state.update { it.copy(mistakesLoading = true, mistakesError = null) }
        viewModelScope.launch {
            when (val result = repository.childMistakes(studentId)) {
                is AppResult.Success -> _state.update { it.copy(mistakes = result.data, mistakesLoading = false, mistakesLoaded = true, mistakesError = null) }
                is AppResult.Failure -> _state.update { it.copy(mistakesLoading = false, mistakesLoaded = true, mistakesError = result.error) }
            }
        }
    }

    fun setReportDays(days: Int) {
        if (_state.value.reportDays == days) return
        _state.update { it.copy(reportDays = days, reportLoaded = false) }
        loadReport()
    }

    private fun loadReport() {
        if (studentId.isBlank()) return
        val days = _state.value.reportDays
        _state.update { it.copy(reportLoading = true, reportError = null) }
        viewModelScope.launch {
            when (val result = repository.childReport(studentId, days)) {
                is AppResult.Success -> _state.update {
                    if (it.reportDays != days) it
                    else it.copy(report = result.data, reportLoading = false, reportLoaded = true, reportError = null, name = result.data.childName.ifBlank { it.name })
                }
                is AppResult.Failure -> _state.update {
                    if (it.reportDays != days) it
                    else it.copy(reportLoading = false, reportLoaded = true, reportError = result.error)
                }
            }
        }
    }

    fun retryTab() {
        loadTab(_state.value.tab, force = true)
    }
}

private fun AppError.isForbidden(): Boolean = (this as? AppError.Api)?.let {
    it.code == "permission_denied" || it.code == "role_forbidden" || it.httpStatus == 403
} ?: false

private fun AppError.isNotFound(): Boolean = (this as? AppError.Api)?.let {
    it.code == "child_not_found" || it.httpStatus == 403 || it.httpStatus == 404
} ?: false

private fun forbiddenCopy(tab: ChildTab, error: AppError): String? = when {
    !error.isForbidden() -> null
    tab == ChildTab.HISTORY -> "Ученик закрыл историю занятий. Диалоги с тьютором, попытки, подсказки и источники недоступны. Попроси ученика включить «Делиться историей занятий» в разделе «Семья и доступ»."
    tab == ChildTab.DIAGNOSTICS -> "Ученик ограничил доступ к диагностикам. Попроси его открыть разрешение «Диагностика» в разделе «Семья и доступ»."
    tab == ChildTab.PLAN -> "Ученик ограничил доступ к учебному плану. Попроси его открыть разрешение «План» в разделе «Семья и доступ»."
    tab == ChildTab.MISTAKES -> "Ученик ограничил доступ к прогрессу и ошибкам. Попроси его открыть разрешение «Прогресс» в разделе «Семья и доступ»."
    tab == ChildTab.REPORT -> "Отчёт недоступен: ученик ограничил доступ к прогрессу. Попроси его открыть разрешение «Прогресс» в разделе «Семья и доступ»."
    else -> "Ученик ограничил доступ к этим данным. Попроси его открыть нужное разрешение в разделе «Семья и доступ»."
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ChildDetailScreen(
    onBack: () -> Unit,
    onOpenHistoryDetail: (HistoryType, String) -> Unit,
) {
    val vm: ChildDetailViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    val tab = state.tab

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        EtTopBar(
            title = state.name.ifBlank { "Кабинет ребёнка" },
            subtitle = state.email.ifBlank { "Прогресс и история — в пределах разрешений ученика" },
            onBack = onBack,
            actions = {
                EtIconButton(
                    icon = Icons.Rounded.Refresh,
                    contentDescription = "Обновить данные",
                    onClick = vm::refresh,
                    enabled = !state.overviewLoading,
                )
            },
        )
        Column(modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4, vertical = Space.x1)) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(Space.x2),
                verticalArrangement = Arrangement.spacedBy(0.dp),
            ) {
                ChildTab.entries.forEach { entry ->
                    FilterPill(
                        text = entry.label,
                        selected = tab == entry,
                        onClick = { vm.setTab(entry) },
                    )
                }
            }
        }
        Box(modifier = Modifier.fillMaxSize()) {
            when (tab) {
                ChildTab.OVERVIEW -> OverviewTab(state, vm)
                ChildTab.HISTORY -> HistoryTab(state, vm, onOpenHistoryDetail)
                ChildTab.DIAGNOSTICS -> DiagnosticsTab(state, vm)
                ChildTab.PLAN -> PlanTab(state, vm)
                ChildTab.MISTAKES -> MistakesTab(state, vm)
                ChildTab.REPORT -> ReportTab(state, vm)
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Overview
// ---------------------------------------------------------------------------

@Composable
private fun OverviewTab(state: ChildDetailUiState, vm: ChildDetailViewModel) {
    val colors = ExamTheme.colors
    when {
        state.overviewLoading && state.overview == null -> FullScreenLoading(label = "Загружаем обзор…")
        state.overviewError != null && state.overview == null -> {
            val error = state.overviewError
            val forbidden = error.isForbidden()
            AppErrorView(
                error = error,
                onRetry = vm::loadOverview,
                title = if (forbidden) "Обзор недоступен" else "Не удалось загрузить обзор",
                modifier = Modifier.fillMaxSize(),
            )
        }
        state.overview != null -> {
            val o = state.overview
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
                verticalArrangement = Arrangement.spacedBy(Space.x3),
            ) {
                if (state.overviewError != null) {
                    item(key = "inline-error") {
                        AppInlineError(
                            message = state.overviewError.userMessage,
                            onRetry = vm::loadOverview,
                        )
                    }
                }
                item(key = "readiness") {
                    ExamCard(modifier = Modifier.fillMaxWidth()) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                text = "ГОТОВНОСТЬ ПО ТЕКУЩИМ ДАННЫМ",
                                style = MaterialTheme.typography.labelSmall,
                                color = colors.muted,
                                modifier = Modifier.weight(1f),
                            )
                            o.readinessPercent?.let { pct ->
                                StatusPill(
                                    text = "$pct%",
                                    tone = when (o.readinessLevel) {
                                        "high" -> StatusTone.SUCCESS
                                        "medium" -> StatusTone.INFO
                                        "low" -> StatusTone.ACCENT
                                        else -> StatusTone.NEUTRAL
                                    },
                                )
                            }
                        }
                        Spacer(Modifier.height(8.dp))
                        Text(
                            text = o.readiness?.let { ru.examtutor.domain.util.ReadinessText.headline(it) }
                                ?: o.readinessPercent?.let { "$it%" }
                                ?: "Пока недостаточно данных для оценки готовности",
                            style = MaterialTheme.typography.titleLarge,
                            color = colors.onSurface,
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = o.readiness?.let { ru.examtutor.domain.util.ReadinessText.basis(it) }
                                ?: "Готовность появится, когда ученик пройдёт диагностику и решит достаточно заданий. Это ориентир, а не прогноз балла.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurfaceVariant,
                        )
                        o.readinessPercent?.let { pct ->
                            Spacer(Modifier.height(8.dp))
                            EtLinearProgress(
                                progress = (pct / 100f).coerceIn(0f, 1f),
                                color = when (o.readinessLevel) {
                                    "high" -> colors.success
                                    "medium" -> colors.primary
                                    "low" -> colors.accent
                                    else -> colors.primary
                                },
                                contentDescription = "Готовность $pct%",
                            )
                        }
                        o.readiness?.disclaimer?.takeIf { it.isNotBlank() }?.let {
                            Spacer(Modifier.height(6.dp))
                            Text(text = it, style = MaterialTheme.typography.bodySmall, color = colors.muted)
                        }
                    }
                }
                o.summary?.let { summary ->
                    item(key = "stats") {
                        Column(verticalArrangement = Arrangement.spacedBy(Space.x2)) {
                            Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                                StatTile(
                                    icon = Icons.Rounded.CheckCircle,
                                    label = "Решено заданий",
                                    value = summary.tasksSolved.toString(),
                                    modifier = Modifier.weight(1f),
                                )
                                StatTile(
                                    icon = Icons.Rounded.Insights,
                                    label = "Точность",
                                    value = if (summary.attemptsCount > 0) "${Math.round(summary.accuracyPercent)}%" else "—",
                                    modifier = Modifier.weight(1f),
                                )
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                                StatTile(
                                    icon = Icons.Rounded.Schedule,
                                    label = "Минут учёбы",
                                    value = summary.studyMinutes.toString(),
                                    modifier = Modifier.weight(1f),
                                )
                                StatTile(
                                    icon = Icons.Rounded.LocalFireDepartment,
                                    label = "Дней подряд",
                                    value = summary.streakDays.toString(),
                                    modifier = Modifier.weight(1f),
                                    accent = colors.accent,
                                )
                            }
                        }
                    }
                }
                if (o.weakTopics.isNotEmpty()) {
                    item(key = "weak-title") {
                        SectionTitle(title = "Зоны роста", overline = "ТЕМЫ, КОТОРЫЕ СТОИТ ПОДТЯНУТЬ")
                    }
                    items(o.weakTopics.take(6), key = { "weak:" + it.topicId }) { topic ->
                        WeakTopicRow(topic)
                    }
                }
                if (o.criticalGaps.isNotEmpty()) {
                    item(key = "gaps-title") {
                        SectionTitle(title = "Критические пробелы", overline = "НАВЫКИ")
                    }
                    items(o.criticalGaps.take(5), key = { "gap:" + it.skillId + ":" + it.title }) { gap ->
                        ChildGapCard(gap)
                    }
                }
                o.planProgress?.let { progress ->
                    item(key = "plan-progress") {
                        ExamCard(modifier = Modifier.fillMaxWidth(), onClick = { vm.setTab(ChildTab.PLAN) }) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(text = "УЧЕБНЫЙ ПЛАН", style = MaterialTheme.typography.labelSmall, color = colors.muted, modifier = Modifier.weight(1f))
                                StatusPill(text = "${progress.percent}%", tone = StatusTone.INFO)
                            }
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = "${progress.completedItems} из ${progress.totalItems} пунктов пройдено",
                                style = MaterialTheme.typography.titleMedium,
                                color = colors.onSurface,
                            )
                            Spacer(Modifier.height(6.dp))
                            EtLinearProgress(progress = (progress.percent / 100f).coerceIn(0f, 1f), contentDescription = "План выполнен на ${progress.percent}%")
                            o.planNextTitle?.let {
                                Spacer(Modifier.height(6.dp))
                                Text(text = "Следующий шаг: $it", style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                            }
                            Spacer(Modifier.height(4.dp))
                            Text(text = "Открыть план →", style = MaterialTheme.typography.labelLarge, color = colors.primary)
                        }
                    }
                }
                if (o.recentAttempts.isNotEmpty()) {
                    item(key = "recent-title") {
                        SectionTitle(title = "Последние задания", overline = "АКТИВНОСТЬ")
                    }
                    items(o.recentAttempts.take(5), key = { "attempt:" + it.id }) { attempt ->
                        ExamCard(modifier = Modifier.fillMaxWidth()) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                StatusPill(
                                    text = if (attempt.isCorrect) "Верно" else "Неверно",
                                    tone = if (attempt.isCorrect) StatusTone.SUCCESS else StatusTone.WARNING,
                                )
                                Spacer(Modifier.weight(1f))
                                DateText.formatDateTime(attempt.createdAt).takeIf { it.isNotBlank() }?.let {
                                    Text(text = it, style = MaterialTheme.typography.labelSmall, color = colors.muted)
                                }
                            }
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = attempt.taskStatementPreview.ifBlank { "Задание" },
                                style = MaterialTheme.typography.bodyLarge,
                                color = colors.onSurface,
                                maxLines = 3,
                                overflow = TextOverflow.Ellipsis,
                            )
                            if (attempt.topicTitle.isNotBlank()) {
                                Spacer(Modifier.height(2.dp))
                                Text(text = attempt.topicTitle, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                            }
                        }
                    }
                }
                o.latestDiagnostic?.let { diag ->
                    item(key = "latest-diag") {
                        ExamCard(modifier = Modifier.fillMaxWidth(), onClick = { vm.setTab(ChildTab.DIAGNOSTICS) }) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(text = "ПОСЛЕДНЯЯ ДИАГНОСТИКА", style = MaterialTheme.typography.labelSmall, color = colors.muted, modifier = Modifier.weight(1f))
                                diag.readinessPercent?.let { StatusPill(text = "Готовность $it%", tone = StatusTone.INFO) }
                            }
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = listOfNotNull(
                                    DateText.formatDateFromIso(diag.completedAt ?: diag.createdAt).takeIf { it.isNotBlank() },
                                    diag.overallLevel?.let { DiagnosticText.overallLevel(it) },
                                    "верно ${diag.correctCount} из ${diag.answeredCount}",
                                ).joinToString(" · "),
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurface,
                            )
                            if (diag.summary.isNotBlank()) {
                                Spacer(Modifier.height(4.dp))
                                Text(text = diag.summary, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis)
                            }
                            Spacer(Modifier.height(4.dp))
                            Text(text = "Открыть диагностику →", style = MaterialTheme.typography.labelLarge, color = colors.primary)
                        }
                    }
                }
                if (o.weakTopics.isEmpty() && o.recentAttempts.isEmpty() && o.latestDiagnostic == null) {
                    item(key = "empty") {
                        Text(
                            text = "Ученик ещё не проходил диагностику и не решал задания. Как только появится активность, здесь будут прогресс, зоны роста и рекомендации.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurfaceVariant,
                        )
                    }
                }
                item(key = "privacy") {
                    Text(
                        text = "Данные доступны только при активной привязке и в пределах разрешений ученика. Ученик может в любой момент закрыть историю или отозвать привязку.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                }
            }
        }
    }
}

@Composable
private fun WeakTopicRow(topic: TopicProgress) {
    val colors = ExamTheme.colors
    val tone = when (topic.status.apiValue) {
        "strong" -> colors.success
        "developing" -> colors.primary
        "weak" -> colors.accent
        else -> colors.muted
    }
    ExamCard(modifier = Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = topic.title.ifBlank { "Тема" },
                style = MaterialTheme.typography.titleMedium,
                color = colors.onSurface,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(8.dp))
            StatusPill(
                text = when (topic.status.apiValue) {
                    "strong" -> "Сильная тема"
                    "developing" -> "В процессе"
                    "weak" -> "Нужно повторить"
                    else -> "Нет данных"
                },
                tone = when (topic.status.apiValue) {
                    "strong" -> StatusTone.SUCCESS
                    "developing" -> StatusTone.INFO
                    "weak" -> StatusTone.ACCENT
                    else -> StatusTone.NEUTRAL
                },
            )
        }
        Spacer(Modifier.height(6.dp))
        EtLinearProgress(progress = (topic.masteryPercent / 100f).coerceIn(0f, 1f), color = tone, contentDescription = "Освоено ${topic.masteryPercent}%")
        Spacer(Modifier.height(4.dp))
        Text(
            text = "Освоено ${topic.masteryPercent}% · попыток: ${topic.attempts} · верно: ${topic.correct}",
            style = MaterialTheme.typography.bodySmall,
            color = colors.muted,
        )
    }
}

@Composable
private fun ChildGapCard(gap: CriticalGap) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth()) {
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
        Text(text = DiagnosticText.gapRecommendation(gap), style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
    }
}

// ---------------------------------------------------------------------------
// History tab
// ---------------------------------------------------------------------------

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun HistoryTab(
    state: ChildDetailUiState,
    vm: ChildDetailViewModel,
    onOpenDetail: (HistoryType, String) -> Unit,
) {
    val colors = ExamTheme.colors
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
        verticalArrangement = Arrangement.spacedBy(Space.x3),
    ) {
        item(key = "history-filters") {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                ExamTextField(
                    value = state.historySearchInput,
                    onValueChange = vm::onHistorySearchChange,
                    placeholder = "Поиск по заданиям и темам",
                    leadingIcon = Icons.Rounded.Search,
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { vm.applyHistorySearch() }),
                    trailingIcon = if (state.historySearchInput.isNotEmpty()) {
                        {
                            EtIconButton(
                                icon = Icons.Rounded.Close,
                                contentDescription = "Очистить поиск",
                                onClick = vm::clearHistorySearch,
                                tint = colors.onSurfaceVariant,
                            )
                        }
                    } else null,
                )
                Spacer(Modifier.height(4.dp))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                    FilterPill(text = "Все", selected = state.historyType == null, onClick = { vm.setHistoryType(null) })
                    HistoryType.entries.forEach { type ->
                        FilterPill(
                            text = type.label,
                            selected = state.historyType == type,
                            onClick = { vm.setHistoryType(type) },
                            icon = historyTypeIcon(type),
                        )
                    }
                }
            }
        }
        when {
            state.historyLoading && state.history.isEmpty() -> item(key = "history-loading") {
                Row(modifier = Modifier.fillMaxWidth().padding(vertical = Space.x6), horizontalArrangement = Arrangement.Center) {
                    CircularProgressIndicator(color = colors.primary, strokeWidth = 2.dp, modifier = Modifier.size(26.dp))
                }
            }
            state.historyError != null && state.history.isEmpty() -> item(key = "history-error") {
                val error = state.historyError
                val forbidden = error.isForbidden()
                AppErrorView(
                    error = error,
                    onRetry = vm::retryTab,
                    title = if (forbidden) "История ребёнка закрыта" else "Не удалось загрузить историю",
                    modifier = Modifier.fillMaxWidth().heightIn(min = 340.dp),
                )
            }
            state.history.isEmpty() -> item(key = "history-empty") {
                Text(
                    text = if (state.historySearchInput.isNotBlank() || state.historyType != null) {
                        "По выбранным фильтрам записей нет. Попробуй изменить тип или поисковый запрос."
                    } else {
                        "У ребёнка пока нет записей: занятий с тьютором, решённых заданий или диагностик."
                    },
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                    modifier = Modifier.padding(top = Space.x4),
                )
            }
            else -> {
                if (state.historyLimited) {
                    item(key = "history-limited") {
                        NoticeBanner(
                            text = buildString {
                                append("История ограничена тарифом ученика")
                                state.historyDays?.let { append(": доступны записи за последние $it дн.") }
                                append(". Более старые записи скрыты.")
                            },
                            tone = NoticeTone.WARNING,
                        )
                    }
                }
                if (state.historyError != null) {
                    item(key = "history-inline-error") {
                        AppInlineError(message = state.historyError.userMessage, onRetry = vm::retryTab)
                    }
                }
                items(state.history, key = { it.type.apiValue + ":" + it.id }) { item ->
                    ChildHistoryRow(item = item, onClick = { onOpenDetail(item.type, item.id) })
                }
                if (state.historyLoading) {
                    item(key = "history-more-loading") {
                        Row(modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp), horizontalArrangement = Arrangement.Center) {
                            CircularProgressIndicator(color = colors.primary, strokeWidth = 2.dp, modifier = Modifier.size(24.dp))
                        }
                    }
                } else if (state.historyHasMore) {
                    item(key = "history-more") {
                        SecondaryButton(text = "Показать ещё", onClick = vm::loadMoreHistory, modifier = Modifier.fillMaxWidth())
                    }
                }
            }
        }
    }
}

@Composable
private fun ChildHistoryRow(item: HistoryItem, onClick: () -> Unit) {
    val colors = ExamTheme.colors
    val whenText = DateText.formatDateTime(item.createdAt).ifBlank { DateText.formatDateFromIso(item.createdAt) }
    ExamCard(modifier = Modifier.fillMaxWidth(), onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusPill(text = item.type.label, tone = historyTypeTone(item.type), icon = historyTypeIcon(item.type))
            Spacer(Modifier.weight(1f))
            if (whenText.isNotBlank()) {
                Text(text = whenText, style = MaterialTheme.typography.labelMedium, color = colors.muted)
            }
        }
        Spacer(Modifier.height(8.dp))
        Text(
            text = item.title,
            style = MaterialTheme.typography.titleMedium,
            color = colors.onSurface,
            maxLines = 3,
            overflow = TextOverflow.Ellipsis,
        )
        if (item.topicTitle.isNotBlank() && item.topicTitle != item.title) {
            Spacer(Modifier.height(2.dp))
            Text(text = item.topicTitle, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
        }
        if (item.resultLabel.isNotBlank()) {
            Spacer(Modifier.height(6.dp))
            StatusPill(
                text = item.resultLabel,
                tone = when {
                    item.isCorrect == true -> StatusTone.SUCCESS
                    item.isCorrect == false -> StatusTone.ERROR
                    item.result == "solved" || item.result == "completed" || item.result == "correct" -> StatusTone.SUCCESS
                    item.result == "solution_shown" || item.result == "partial" -> StatusTone.ACCENT
                    item.result == "in_progress" -> StatusTone.INFO
                    else -> StatusTone.NEUTRAL
                },
            )
        }
        Row(modifier = Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            if (item.type == HistoryType.TUTOR_SESSION) {
                Text(
                    text = "подсказок: ${item.hintsUsed} · попыток: ${item.attempts}",
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                    modifier = Modifier.weight(1f),
                )
            } else {
                Spacer(Modifier.weight(1f))
            }
            Icon(Icons.Rounded.ChevronRight, contentDescription = "Открыть запись", tint = colors.muted, modifier = Modifier.size(20.dp))
        }
    }
}

// ---------------------------------------------------------------------------
// Diagnostics tab
// ---------------------------------------------------------------------------

@Composable
private fun DiagnosticsTab(state: ChildDetailUiState, vm: ChildDetailViewModel) {
    val colors = ExamTheme.colors
    val openId = state.openDiagnosticId
    if (openId != null) {
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
            verticalArrangement = Arrangement.spacedBy(Space.x3),
        ) {
            item(key = "back-to-list") {
                EtTextButton(
                    text = "← Ко всем диагностикам",
                    onClick = vm::closeDiagnostic,
                    enabled = state.diagnosticDetailLoadingFor == null,
                )
            }
            when {
                state.diagnosticDetailLoadingFor != null && state.diagnosticDetail == null -> item(key = "diag-loading") {
                    FullScreenLoading(label = "Загружаем результат…")
                }
                state.diagnosticDetailError != null && state.diagnosticDetail == null -> item(key = "diag-error") {
                    val error = state.diagnosticDetailError
                    AppErrorView(
                        error = error,
                        onRetry = vm::retryDiagnostic,
                        title = if (error.isForbidden()) "Результат диагностики закрыт" else "Не удалось загрузить результат",
                        modifier = Modifier.fillMaxWidth().heightIn(min = 340.dp),
                    )
                }
                state.diagnosticDetail != null -> diagnosticDetailItems(state.diagnosticDetail)
            }
        }
        return
    }
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
        verticalArrangement = Arrangement.spacedBy(Space.x3),
    ) {
        when {
            state.diagnosticsLoading && state.diagnostics.isEmpty() -> item(key = "diag-list-loading") {
                Row(modifier = Modifier.fillMaxWidth().padding(vertical = Space.x6), horizontalArrangement = Arrangement.Center) {
                    CircularProgressIndicator(color = colors.primary, strokeWidth = 2.dp, modifier = Modifier.size(26.dp))
                }
            }
            state.diagnosticsError != null && state.diagnostics.isEmpty() -> item(key = "diag-list-error") {
                val error = state.diagnosticsError
                AppErrorView(
                    error = error,
                    onRetry = vm::retryTab,
                    title = if (error.isForbidden()) "Диагностики закрыты" else "Не удалось загрузить диагностики",
                    modifier = Modifier.fillMaxWidth().heightIn(min = 340.dp),
                )
            }
            state.diagnostics.isEmpty() -> item(key = "diag-empty") {
                Text(
                    text = "У ребёнка пока нет завершённых диагностик. Диагностика помогает понять сильные темы, пробелы и с чего начать подготовку.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                    modifier = Modifier.padding(top = Space.x4),
                )
            }
            else -> {
                if (state.diagnosticsError != null) {
                    item(key = "diag-list-inline-error") { AppInlineError(message = state.diagnosticsError.userMessage, onRetry = vm::retryTab) }
                }
                items(state.diagnostics, key = { "diag:" + it.id }) { item ->
                    ChildDiagnosticCard(item = item, onClick = { vm.openDiagnostic(item.sessionId) })
                }
            }
        }
    }
}

@Composable
private fun ChildDiagnosticCard(item: ChildDiagnosticItem, onClick: () -> Unit) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth(), onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusPill(
                text = item.readinessPercent?.let { "Готовность $it%" } ?: "Диагностика",
                tone = when (item.readinessLevel) {
                    "high" -> StatusTone.SUCCESS
                    "medium" -> StatusTone.INFO
                    "low" -> StatusTone.ACCENT
                    else -> StatusTone.NEUTRAL
                },
            )
            Spacer(Modifier.weight(1f))
            DateText.formatDateFromIso(item.completedAt ?: item.createdAt).takeIf { it.isNotBlank() }?.let {
                Text(text = it, style = MaterialTheme.typography.labelMedium, color = colors.muted)
            }
        }
        Spacer(Modifier.height(6.dp))
        Text(
            text = item.overallLevel?.let { DiagnosticText.overallLevel(it) } ?: "Результат диагностики",
            style = MaterialTheme.typography.titleMedium,
            color = colors.onSurface,
        )
        Spacer(Modifier.height(4.dp))
        Text(
            text = "Верно ${item.correctCount} из ${item.answeredCount} · вопросов: ${item.totalQuestions}",
            style = MaterialTheme.typography.bodyMedium,
            color = colors.onSurfaceVariant,
        )
        if (item.summary.isNotBlank()) {
            Spacer(Modifier.height(4.dp))
            Text(text = item.summary, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis)
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(text = "Открыть результат", style = MaterialTheme.typography.labelLarge, color = colors.primary, modifier = Modifier.weight(1f))
            Icon(Icons.Rounded.ChevronRight, contentDescription = null, tint = colors.primary, modifier = Modifier.size(20.dp))
        }
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.diagnosticDetailItems(diag: DiagnosticResult) {
    item(key = "diag-headline") {
        ExamCard(modifier = Modifier.fillMaxWidth()) {
            Text(text = "УРОВЕНЬ ПО ИТОГАМ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
            Spacer(Modifier.height(2.dp))
            Text(
                text = diag.overallLevel?.let { DiagnosticText.overallLevel(it) } ?: "Результат диагностики",
                style = MaterialTheme.typography.headlineSmall,
                color = ExamTheme.colors.onSurface,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = listOfNotNull(
                    diag.completedAt?.let { DateText.formatDateTime(it).takeIf { t -> t.isNotBlank() } },
                    diag.readinessPercent.takeIf { it > 0 }?.let { "готовность $it%" },
                    "верно ${diag.correctCount} из ${diag.answeredCount}",
                ).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall,
                color = ExamTheme.colors.onSurfaceVariant,
            )
            if (diag.summary.isNotBlank()) {
                Spacer(Modifier.height(8.dp))
                Text(text = diag.summary, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
            }
            if (diag.basis.isNotBlank()) {
                Spacer(Modifier.height(6.dp))
                Text(text = diag.basis, style = MaterialTheme.typography.bodySmall, color = ExamTheme.colors.muted)
            }
            Spacer(Modifier.height(8.dp))
            EtLinearProgress(
                progress = (diag.readinessPercent / 100f).coerceIn(0f, 1f),
                color = when (diag.readinessLevel) {
                    "high" -> ExamTheme.colors.success
                    "medium" -> ExamTheme.colors.primary
                    "low" -> ExamTheme.colors.accent
                    else -> ExamTheme.colors.primary
                },
                contentDescription = "Готовность ${diag.readinessPercent}%",
            )
            DiagnosticText.stopReason(diag.stopReason)?.let {
                Spacer(Modifier.height(8.dp))
                NoticeBanner(text = it, tone = NoticeTone.INFO)
            }
            val confidence = DiagnosticText.confidenceLabel(diag.confidenceLabel ?: diag.confidence)
            if (confidence != null) {
                Spacer(Modifier.height(8.dp))
                StatusPill(text = "Уверенность оценки: $confidence", tone = StatusTone.NEUTRAL)
            }
        }
    }
    if (diag.criticalGaps.isNotEmpty()) {
        item(key = "diag-gaps-title") {
            SectionTitle(title = "Критические пробелы", overline = "ЧТО ЗАКРЫТЬ В ПЕРВУЮ ОЧЕРЕДЬ")
        }
        items(diag.criticalGaps.size, key = { "gap:" + diag.criticalGaps[it].skillId + ":" + diag.criticalGaps[it].title }) { index ->
            ChildGapCard(diag.criticalGaps[index])
        }
    }
    if (diag.recommendedTopicOrder.isNotEmpty()) {
        item(key = "diag-order") {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Text(text = "РЕКОМЕНДУЕМЫЙ ПОРЯДОК ТЕМ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
                diag.recommendedTopicOrder.forEachIndexed { index, topic ->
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
                            Text(
                                text = "освоено ${topic.masteryPercent}%" + if (topic.estimatedMinutes > 0) " · ~${topic.estimatedMinutes} мин" else "",
                                style = MaterialTheme.typography.bodySmall,
                                color = ExamTheme.colors.muted,
                            )
                        }
                    }
                }
                diag.recommendedSessionsPerWeek?.let { sessions ->
                    Spacer(Modifier.height(10.dp))
                    NoticeBanner(
                        text = "Рекомендуемый темп: $sessions ${if (sessions % 10 == 1 && sessions % 100 != 11) "занятие" else "занятия"} в неделю.",
                        tone = NoticeTone.INFO,
                    )
                }
            }
        }
    }
    if (diag.topics.isNotEmpty()) {
        item(key = "diag-topics-title") {
            SectionTitle(title = "Темы", overline = "СИЛЬНЫЕ И СЛАБЫЕ СТОРОНЫ")
        }
        items(diag.topics.size, key = { "topic:" + diag.topics[it].topicId }) { index ->
            val topic = diag.topics[index]
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(text = topic.title.ifBlank { "Тема" }, style = MaterialTheme.typography.titleMedium, color = ExamTheme.colors.onSurface, modifier = Modifier.weight(1f))
                    StatusPill(
                        text = when (topic.status.apiValue) {
                            "strong" -> "Уверенно"
                            "developing" -> "В процессе"
                            "weak" -> "Нужно повторить"
                            else -> "Нет данных"
                        },
                        tone = when (topic.status.apiValue) {
                            "strong" -> StatusTone.SUCCESS
                            "developing" -> StatusTone.INFO
                            "weak" -> StatusTone.ACCENT
                            else -> StatusTone.NEUTRAL
                        },
                    )
                }
                Spacer(Modifier.height(6.dp))
                EtLinearProgress(
                    progress = topic.mastery.toFloat().coerceIn(0f, 1f),
                    color = when (topic.status.apiValue) {
                        "strong" -> ExamTheme.colors.success
                        "developing" -> ExamTheme.colors.primary
                        "weak" -> ExamTheme.colors.accent
                        else -> ExamTheme.colors.muted
                    },
                    contentDescription = "Освоено ${(topic.mastery * 100).toInt()}%",
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "Освоено ${(topic.mastery * 100).toInt()}% · попыток: ${topic.attempts} · верно: ${topic.correct}",
                    style = MaterialTheme.typography.bodySmall,
                    color = ExamTheme.colors.muted,
                )
            }
        }
    }
    if (diag.skills.isNotEmpty()) {
        item(key = "diag-skills-title") {
            SectionTitle(title = "Навыки", overline = "ТОЧЕЧНАЯ ДИАГНОСТИКА")
        }
        items(diag.skills.size, key = { "skill:" + diag.skills[it].skillId + ":" + diag.skills[it].title }) { index ->
            val skill = diag.skills[index]
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(text = skill.title.ifBlank { skill.skillCode }, style = MaterialTheme.typography.bodyLarge, color = ExamTheme.colors.onSurface)
                        if (skill.topicTitle.isNotBlank()) {
                            Text(text = skill.topicTitle, style = MaterialTheme.typography.bodySmall, color = ExamTheme.colors.onSurfaceVariant)
                        }
                    }
                    StatusPill(
                        text = "${skill.masteryPercent}% · ${skill.statusLabel}",
                        tone = when (skill.status) {
                            "strong" -> StatusTone.SUCCESS
                            "developing" -> StatusTone.INFO
                            "weak" -> StatusTone.ACCENT
                            else -> StatusTone.NEUTRAL
                        },
                    )
                }
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "Уверенность оценки: ${skill.confidencePercent}% · попыток: ${skill.attempts}",
                    style = MaterialTheme.typography.bodySmall,
                    color = ExamTheme.colors.muted,
                )
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Plan tab
// ---------------------------------------------------------------------------

@Composable
private fun PlanTab(state: ChildDetailUiState, vm: ChildDetailViewModel) {
    val colors = ExamTheme.colors
    when {
        state.planLoading && state.plan == null -> FullScreenLoading(label = "Загружаем план…")
        state.planError != null && state.plan == null -> {
            val error = state.planError
            AppErrorView(
                error = error,
                onRetry = vm::retryTab,
                title = if (error.isForbidden()) "План закрыт учеником" else "Не удалось загрузить план",
                modifier = Modifier.fillMaxSize(),
            )
        }
        state.plan == null -> Box(Modifier.fillMaxSize().padding(Space.x4)) {
            Text(
                text = "Учебный план ещё не сформирован. Обычно он появляется после первой диагностики. Попроси ученика пройти диагностику — и план появится здесь.",
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
        }
        else -> {
            val plan = state.plan
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
                verticalArrangement = Arrangement.spacedBy(Space.x3),
            ) {
                item(key = "plan-head") {
                    ExamCard(modifier = Modifier.fillMaxWidth()) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                text = "${plan.examType.fullLabel} · цель ${plan.targetScore} первичных",
                                style = MaterialTheme.typography.labelMedium,
                                color = colors.onSurfaceVariant,
                                modifier = Modifier.weight(1f),
                            )
                            StatusPill(text = "${plan.progressPercent}%", tone = StatusTone.INFO)
                        }
                        Spacer(Modifier.height(6.dp))
                        Text(
                            text = "Пройдено ${plan.completedItems} из ${plan.totalItems} пунктов плана",
                            style = MaterialTheme.typography.titleMedium,
                            color = colors.onSurface,
                        )
                        Spacer(Modifier.height(6.dp))
                        EtLinearProgress(progress = (plan.progressPercent / 100f).coerceIn(0f, 1f), contentDescription = "План выполнен на ${plan.progressPercent}%")
                        if (plan.rationale.isNotBlank()) {
                            Spacer(Modifier.height(8.dp))
                            Text(text = plan.rationale, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                        }
                    }
                }
                items(plan.items, key = { "plan-item:" + it.id }) { item ->
                    val done = item.status == PlanItemStatus.COMPLETED
                    ExamCard(
                        modifier = Modifier.fillMaxWidth(),
                        containerColor = if (done) colors.surfaceVariant else null,
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                text = "${item.position}.",
                                style = MaterialTheme.typography.labelLarge,
                                color = colors.primary,
                                modifier = Modifier.width(24.dp),
                            )
                            Text(
                                text = item.title,
                                style = MaterialTheme.typography.titleMedium,
                                color = if (done) colors.onSurfaceVariant else colors.onSurface,
                                modifier = Modifier.weight(1f),
                            )
                            Spacer(Modifier.width(6.dp))
                            StatusPill(
                                text = item.status.label,
                                tone = when (item.status) {
                                    PlanItemStatus.COMPLETED -> StatusTone.SUCCESS
                                    PlanItemStatus.IN_PROGRESS -> StatusTone.INFO
                                    else -> StatusTone.NEUTRAL
                                },
                            )
                        }
                        if (item.description.isNotBlank()) {
                            Spacer(Modifier.height(4.dp))
                            Text(text = item.description, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                        }
                        val meta = buildList {
                            if (item.topic.title.isNotBlank()) add(item.topic.title)
                            if (item.estimatedMinutes > 0) add("~${item.estimatedMinutes} мин")
                            item.masteryAtPlan?.let { add("освоено было ${(it * 100).toInt()}%") }
                        }.joinToString(" · ")
                        if (meta.isNotBlank()) {
                            Spacer(Modifier.height(4.dp))
                            Text(text = meta, style = MaterialTheme.typography.bodySmall, color = colors.muted)
                        }
                    }
                }
                if (plan.items.isEmpty()) {
                    item(key = "plan-empty") {
                        Text(text = "В плане пока нет пунктов.", style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Mistakes tab
// ---------------------------------------------------------------------------

@Composable
private fun MistakesTab(state: ChildDetailUiState, vm: ChildDetailViewModel) {
    val colors = ExamTheme.colors
    when {
        state.mistakesLoading && state.mistakes.isEmpty() -> FullScreenLoading(label = "Загружаем ошибки…")
        state.mistakesError != null && state.mistakes.isEmpty() -> {
            val error = state.mistakesError
            AppErrorView(
                error = error,
                onRetry = vm::retryTab,
                title = if (error.isForbidden()) "Ошибки закрыты" else "Не удалось загрузить ошибки",
                modifier = Modifier.fillMaxSize(),
            )
        }
        state.mistakes.isEmpty() -> Box(Modifier.fillMaxSize().padding(Space.x4)) {
            Text(
                text = "Ошибок пока нет — ученик либо ещё не ошибался, либо уже исправил все ошибки.",
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
        }
        else -> LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
            verticalArrangement = Arrangement.spacedBy(Space.x3),
        ) {
            item(key = "mistakes-summary") {
                Text(
                    text = "Открытых ошибок: ${state.mistakes.count { it.isOpen }} · исправлено: ${state.mistakes.count { !it.isOpen }}. Исправить ошибку может только ученик.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.muted,
                )
            }
            items(state.mistakes, key = { "mistake:" + it.id }) { item ->
                ExamCard(modifier = Modifier.fillMaxWidth()) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        StatusPill(
                            text = if (item.isOpen) "Нужно повторить" else "Исправлено",
                            tone = if (item.isOpen) StatusTone.ACCENT else StatusTone.SUCCESS,
                        )
                        Spacer(Modifier.weight(1f))
                        DateText.formatDateTime(item.lastAttemptAt).takeIf { it.isNotBlank() }?.let {
                            Text(text = it, style = MaterialTheme.typography.labelSmall, color = colors.muted)
                        }
                    }
                    Spacer(Modifier.height(6.dp))
                    MathText(
                        text = item.statementPreview.ifBlank { "Задание" },
                        style = MaterialTheme.typography.titleMedium,
                        color = colors.onSurface,
                    )
                    if (item.topicTitle.isNotBlank()) {
                        Spacer(Modifier.height(2.dp))
                        Text(text = item.topicTitle, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                    }
                    Spacer(Modifier.height(6.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        StatusPill(text = item.errorTypeLabel, tone = StatusTone.WARNING)
                        StatusPill(text = "Ошибок: ${item.wrongCount.coerceAtLeast(1)}")
                    }
                    if (item.recommendedAction.isNotBlank()) {
                        Spacer(Modifier.height(6.dp))
                        Text(text = item.recommendedAction, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Report tab
// ---------------------------------------------------------------------------

@Composable
private fun ReportTab(state: ChildDetailUiState, vm: ChildDetailViewModel) {
    val colors = ExamTheme.colors
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
        verticalArrangement = Arrangement.spacedBy(Space.x3),
    ) {
        item(key = "report-period") {
            Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                FilterPill(text = "14 дней", selected = state.reportDays == 14, onClick = { vm.setReportDays(14) }, enabled = !state.reportLoading)
                FilterPill(text = "30 дней", selected = state.reportDays == 30, onClick = { vm.setReportDays(30) }, enabled = !state.reportLoading)
                FilterPill(text = "90 дней", selected = state.reportDays == 90, onClick = { vm.setReportDays(90) }, enabled = !state.reportLoading)
            }
        }
        when {
            state.reportLoading && state.report == null -> item(key = "report-loading") {
                FullScreenLoading(label = "Готовим отчёт…")
            }
            state.reportError != null && state.report == null -> item(key = "report-error") {
                val error = state.reportError
                AppErrorView(
                    error = error,
                    onRetry = vm::retryTab,
                    title = if (error.isForbidden()) "Отчёт закрыт учеником" else "Не удалось получить отчёт",
                    modifier = Modifier.fillMaxWidth().heightIn(min = 340.dp),
                )
            }
            state.report == null -> item(key = "report-empty") {
                Text(
                    text = "Отчёт пока недоступен. Обычно он появляется, когда у ученика есть диагностика или несколько решённых заданий.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                )
            }
            else -> {
                val r = state.report
                if (state.reportError != null) {
                    item(key = "report-inline-error") { AppInlineError(message = state.reportError.userMessage, onRetry = vm::retryTab) }
                }
                item(key = "report-summary") {
                    ExamCard(modifier = Modifier.fillMaxWidth()) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(text = "ОТЧЁТ ДЛЯ РОДИТЕЛЯ", style = MaterialTheme.typography.labelSmall, color = colors.muted, modifier = Modifier.weight(1f))
                            StatusPill(
                                text = if (r.extended) "Расширенный · Family" else "Базовый",
                                tone = if (r.extended) StatusTone.SUCCESS else StatusTone.NEUTRAL,
                            )
                        }
                        Spacer(Modifier.height(4.dp))
                        val period = listOfNotNull(
                            DateText.formatDateFromIso(r.periodStart).takeIf { it.isNotBlank() },
                            DateText.formatDateFromIso(r.periodEnd).takeIf { it.isNotBlank() },
                        ).joinToString(" — ")
                        if (period.isNotBlank()) {
                            Text(text = "Период: $period", style = MaterialTheme.typography.bodyMedium, color = colors.onSurface)
                        }
                        r.generatedAt?.let { DateText.formatDateTime(it).takeIf { t -> t.isNotBlank() } }?.let {
                            Text(text = "Сформирован: $it", style = MaterialTheme.typography.bodySmall, color = colors.muted)
                        }
                        if (!r.extended) {
                            Spacer(Modifier.height(8.dp))
                            NoticeBanner(
                                text = "Это базовый отчёт. Сравнение периодов, динамика и расширенные семейные отчёты доступны на тарифе Family.",
                                tone = NoticeTone.INFO,
                            )
                        }
                        if (r.summary.isNotBlank()) {
                            Spacer(Modifier.height(8.dp))
                            Text(text = r.summary, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                        }
                    }
                }
                item(key = "report-readiness") {
                    ExamCard(modifier = Modifier.fillMaxWidth()) {
                        val readiness = r.readiness
                        if (readiness == null) {
                            Text(text = "ГОТОВНОСТЬ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = "Готовность пока не рассчитана: недостаточно данных.",
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurfaceVariant,
                            )
                        } else {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(text = "ГОТОВНОСТЬ", style = MaterialTheme.typography.labelSmall, color = colors.muted, modifier = Modifier.weight(1f))
                                readiness.percent?.let { pct ->
                                    StatusPill(
                                        text = "$pct%",
                                        tone = when (readiness.level) {
                                            "high" -> StatusTone.SUCCESS
                                            "medium" -> StatusTone.INFO
                                            "low" -> StatusTone.ACCENT
                                            else -> StatusTone.NEUTRAL
                                        },
                                    )
                                }
                            }
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = ru.examtutor.domain.util.ReadinessText.headline(readiness),
                                style = MaterialTheme.typography.titleMedium,
                                color = colors.onSurface,
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(
                                text = ru.examtutor.domain.util.ReadinessText.basis(readiness),
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurfaceVariant,
                            )
                            readiness.percent?.let { pct ->
                                Spacer(Modifier.height(6.dp))
                                EtLinearProgress(
                                    progress = (pct / 100f).coerceIn(0f, 1f),
                                    color = when (readiness.level) {
                                        "high" -> colors.success
                                        "medium" -> colors.primary
                                        "low" -> colors.accent
                                        else -> colors.primary
                                    },
                                    contentDescription = "Готовность $pct%",
                                )
                            }
                            readiness.disclaimer.takeIf { it.isNotBlank() }?.let {
                                Spacer(Modifier.height(6.dp))
                                Text(text = it, style = MaterialTheme.typography.bodySmall, color = colors.muted)
                            }
                        }
                    }
                }
                r.stats?.let { stats ->
                    item(key = "report-stats") {
                        Column(verticalArrangement = Arrangement.spacedBy(Space.x2)) {
                            Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                                StatTile(
                                    icon = Icons.Rounded.CheckCircle,
                                    label = "Решено заданий",
                                    value = (stats.tasksSolved ?: 0).toString(),
                                    modifier = Modifier.weight(1f),
                                )
                                StatTile(
                                    icon = Icons.Rounded.Insights,
                                    label = "Точность",
                                    value = (stats.attemptsCount ?: 0).let { if (it > 0) "${Math.round(stats.accuracyPercent ?: 0.0)}%" else "—" },
                                    modifier = Modifier.weight(1f),
                                )
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                                StatTile(
                                    icon = Icons.Rounded.Schedule,
                                    label = "Минут учёбы",
                                    value = (stats.studyMinutes ?: 0).toString(),
                                    modifier = Modifier.weight(1f),
                                )
                                StatTile(
                                    icon = Icons.Rounded.LocalFireDepartment,
                                    label = "Активных дней",
                                    value = (stats.activeDays ?: 0).toString(),
                                    modifier = Modifier.weight(1f),
                                    accent = colors.accent,
                                )
                            }
                        }
                    }
                }
                if (r.weakTopics.isNotEmpty()) {
                    item(key = "report-weak-title") {
                        SectionTitle(title = "Зоны роста", overline = "СЛАБЫЕ ТЕМЫ")
                    }
                    items(r.weakTopics.take(6), key = { "rweak:" + it.topicId }) { topic ->
                        WeakTopicRow(topic)
                    }
                }
                if (r.criticalGaps.isNotEmpty()) {
                    item(key = "report-gaps-title") {
                        SectionTitle(title = "Критические пробелы", overline = "НАВЫКИ")
                    }
                    items(r.criticalGaps.take(6), key = { "rgap:" + it.skillId + ":" + it.title }) { gap ->
                        ChildGapCard(gap)
                    }
                }
                if (r.recentActivity.any { it.totalEvents > 0 || it.attempts > 0 }) {
                    item(key = "report-activity-title") {
                        SectionTitle(title = "Активность по дням", overline = "ДИНАМИКА ЗА ПЕРИОД")
                    }
                    items(r.recentActivity.filter { it.totalEvents > 0 || it.attempts > 0 }.takeLast(14).reversed(), key = { "day:" + it.rawDate }) { day ->
                        ExamCard(modifier = Modifier.fillMaxWidth()) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    text = DateText.formatDateFromIso(day.rawDate).ifBlank { day.rawDate },
                                    style = MaterialTheme.typography.labelLarge,
                                    color = colors.onSurface,
                                    modifier = Modifier.weight(1f),
                                )
                                val bits = buildList {
                                    if (day.attempts > 0) add("заданий: ${day.attempts}")
                                    if (day.correct > 0) add("верно: ${day.correct}")
                                    if (day.tutorSessions > 0) add("тьютор: ${day.tutorSessions}")
                                    if (day.minutes > 0) add("${day.minutes} мин")
                                }
                                Text(text = bits.joinToString(" · ").ifBlank { "был(а) в приложении" }, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                            }
                        }
                    }
                }
                r.planProgress?.let { progress ->
                    item(key = "report-plan") {
                        ExamCard(modifier = Modifier.fillMaxWidth()) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(text = "УЧЕБНЫЙ ПЛАН", style = MaterialTheme.typography.labelSmall, color = colors.muted, modifier = Modifier.weight(1f))
                                StatusPill(text = "${progress.percent}%", tone = StatusTone.INFO)
                            }
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = "Пройдено ${progress.completedItems} из ${progress.totalItems} пунктов плана",
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurface,
                            )
                            Spacer(Modifier.height(6.dp))
                            EtLinearProgress(progress = (progress.percent / 100f).coerceIn(0f, 1f), contentDescription = "План выполнен на ${progress.percent}%")
                        }
                    }
                }
                r.latestDiagnostic?.let { diag ->
                    item(key = "report-diag") {
                        ExamCard(modifier = Modifier.fillMaxWidth(), onClick = { vm.setTab(ChildTab.DIAGNOSTICS) }) {
                            Text(text = "ПОСЛЕДНЯЯ ДИАГНОСТИКА", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                            Spacer(Modifier.height(4.dp))
                            Text(
                                text = listOfNotNull(
                                    DateText.formatDateFromIso(diag.completedAt ?: diag.createdAt).takeIf { it.isNotBlank() },
                                    diag.readinessPercent?.let { "готовность $it%" },
                                    "верно ${diag.correctCount} из ${diag.answeredCount}",
                                ).joinToString(" · "),
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurface,
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(text = "Открыть диагностику →", style = MaterialTheme.typography.labelLarge, color = colors.primary)
                        }
                    }
                }
                if (r.recommendations.isNotEmpty()) {
                    item(key = "report-recs-title") {
                        SectionTitle(title = "Рекомендации", overline = "ЧТО СДЕЛАТЬ ДАЛЬШЕ")
                    }
                    item(key = "report-recs") {
                        ExamCard(modifier = Modifier.fillMaxWidth()) {
                            r.recommendations.forEachIndexed { index, rec ->
                                if (index > 0) Spacer(Modifier.height(8.dp))
                                Row(verticalAlignment = Alignment.Top) {
                                    Text(
                                        text = "${index + 1}.",
                                        style = MaterialTheme.typography.labelLarge,
                                        color = colors.primary,
                                        modifier = Modifier.width(22.dp),
                                    )
                                    Text(text = rec, style = MaterialTheme.typography.bodyMedium, color = colors.onSurface, modifier = Modifier.weight(1f))
                                }
                            }
                        }
                    }
                }
                item(key = "report-note") {
                    Text(
                        text = "Отчёт формируется по данным на сервере и не является прогнозом экзаменационного балла. Ученик может ограничить доступ к прогрессу или отозвать привязку в любой момент.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                }
            }
        }
    }
}
