package ru.examtutor.feature.history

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
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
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
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtIconButton
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.HistoryFilter
import ru.examtutor.domain.model.HistoryItem
import ru.examtutor.domain.model.HistoryType
import ru.examtutor.domain.repository.HistoryRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.StatusPill
import ru.examtutor.feature.components.StatusTone
import ru.examtutor.feature.components.historyTypeIcon
import ru.examtutor.feature.components.historyTypeTone
import ru.examtutor.feature.components.humanDuration
import javax.inject.Inject

data class HistoryUiState(
    val loading: Boolean = true,
    val refreshing: Boolean = false,
    val loadingMore: Boolean = false,
    val error: AppError? = null,
    val items: List<HistoryItem> = emptyList(),
    val total: Int = 0,
    val type: HistoryType? = null,
    val result: String? = null,
    val searchInput: String = "",
    val appliedSearch: String = "",
    val days: Int? = null,
    val historyLimited: Boolean = false,
    val historyDays: Int? = null,
    val hasMore: Boolean = false,
) {
    val hasActiveFilters: Boolean
        get() = type != null || result != null || searchInput.isNotBlank() || days != null
}

internal fun historyResultOptions(type: HistoryType?): List<Pair<String, String>> = when (type) {
    HistoryType.TUTOR_SESSION -> listOf(
        "solved" to "Решено",
        "solution_shown" to "С разбором",
        "in_progress" to "В процессе",
    )
    HistoryType.DIAGNOSTIC -> listOf(
        "completed" to "Завершена",
        "in_progress" to "В процессе",
        "abandoned" to "Прервана",
    )
    HistoryType.TASK_ATTEMPT -> listOf(
        "correct" to "Верно",
        "incorrect" to "Неверно",
        "partial" to "Частично",
    )
    null -> listOf(
        "correct" to "Верно",
        "incorrect" to "Неверно",
        "solved" to "Решено",
        "completed" to "Завершена",
    )
}

@HiltViewModel
class HistoryViewModel @Inject constructor(
    private val repository: HistoryRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(HistoryUiState())
    val state: StateFlow<HistoryUiState> = _state.asStateFlow()
    private var searchJob: Job? = null

    init {
        load()
    }

    private fun currentFilter(offset: Int = 0): HistoryFilter {
        val s = _state.value
        return HistoryFilter(
            type = s.type,
            result = s.result,
            search = s.appliedSearch,
            days = s.days,
            limit = 30,
            offset = offset,
        )
    }

    fun load() {
        _state.update { it.copy(loading = it.items.isEmpty(), error = null) }
        viewModelScope.launch {
            when (val result = repository.history(currentFilter())) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        loading = false,
                        refreshing = false,
                        error = null,
                        items = result.data.items,
                        total = result.data.total,
                        historyLimited = result.data.historyLimited,
                        historyDays = result.data.historyDays,
                        hasMore = result.data.items.size < result.data.total,
                    )
                }
                is AppResult.Failure -> _state.update {
                    it.copy(loading = false, refreshing = false, error = result.error)
                }
            }
        }
    }

    fun refresh() {
        if (_state.value.loading || _state.value.refreshing) return
        _state.update { it.copy(refreshing = true, error = null) }
        viewModelScope.launch {
            when (val result = repository.history(currentFilter())) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        loading = false,
                        refreshing = false,
                        error = null,
                        items = result.data.items,
                        total = result.data.total,
                        historyLimited = result.data.historyLimited,
                        historyDays = result.data.historyDays,
                        hasMore = result.data.items.size < result.data.total,
                    )
                }
                is AppResult.Failure -> _state.update {
                    it.copy(refreshing = false, error = if (it.items.isEmpty()) result.error else null)
                }
            }
        }
    }

    fun loadMore() {
        val current = _state.value
        if (current.loadingMore || current.loading || current.refreshing || !current.hasMore) return
        _state.update { it.copy(loadingMore = true) }
        viewModelScope.launch {
            when (val result = repository.history(currentFilter(offset = current.items.size))) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        loadingMore = false,
                        items = (it.items + result.data.items).distinctBy { item -> item.type.apiValue + item.id },
                        total = result.data.total,
                        hasMore = it.items.size + result.data.items.size < result.data.total,
                        historyLimited = result.data.historyLimited,
                        historyDays = result.data.historyDays,
                    )
                }
                is AppResult.Failure -> _state.update { it.copy(loadingMore = false, error = result.error) }
            }
        }
    }

    fun setType(type: HistoryType?) {
        if (_state.value.type == type) return
        val resetResult = _state.value.result != null
        _state.update { it.copy(type = type, result = null, error = null, items = emptyList(), loading = true) }
        if (resetResult) load() else load()
    }

    fun setResult(result: String?) {
        if (_state.value.result == result) return
        _state.update { it.copy(result = result, error = null, items = emptyList(), loading = true) }
        load()
    }

    fun setDays(days: Int?) {
        if (_state.value.days == days) return
        _state.update { it.copy(days = days, error = null, items = emptyList(), loading = true) }
        load()
    }

    fun onSearchChange(value: String) {
        _state.update { it.copy(searchInput = value.take(120)) }
        searchJob?.cancel()
        searchJob = viewModelScope.launch {
            delay(450)
            applySearch()
        }
    }

    fun applySearchNow() {
        searchJob?.cancel()
        applySearch()
    }

    private fun applySearch() {
        val value = _state.value.searchInput.trim()
        if (value == _state.value.appliedSearch) return
        _state.update { it.copy(appliedSearch = value, error = null, items = emptyList(), loading = true) }
        load()
    }

    fun clearSearch() {
        searchJob?.cancel()
        if (_state.value.searchInput.isEmpty() && _state.value.appliedSearch.isEmpty()) return
        _state.update { it.copy(searchInput = "", appliedSearch = "", error = null, items = emptyList(), loading = true) }
        load()
    }

    fun resetFilters() {
        searchJob?.cancel()
        _state.update {
            it.copy(
                type = null,
                result = null,
                searchInput = "",
                appliedSearch = "",
                days = null,
                error = null,
                items = emptyList(),
                loading = true,
            )
        }
        load()
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun HistoryScreen(
    onBack: () -> Unit,
    onOpenDetail: (HistoryType, String) -> Unit,
) {
    val vm: HistoryViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors

    // После удаления диалога/возврата с детали список должен обновиться.
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        EtTopBar(
            title = "История занятий",
            subtitle = if (state.total > 0) "Найдено: ${state.total}" else "Занятия, задания и диагностики",
            onBack = onBack,
            actions = {
                EtIconButton(
                    icon = Icons.Rounded.Refresh,
                    contentDescription = "Обновить историю",
                    onClick = vm::refresh,
                    enabled = !state.refreshing && !state.loading,
                )
            },
        )
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
            verticalArrangement = Arrangement.spacedBy(Space.x3),
        ) {
            item(key = "filters") {
                HistoryFilterCard(
                    state = state,
                    onType = vm::setType,
                    onResult = vm::setResult,
                    onDays = vm::setDays,
                    onSearch = vm::onSearchChange,
                    onSearchNow = vm::applySearchNow,
                    onClearSearch = vm::clearSearch,
                )
            }
            if (state.historyLimited && !state.error.isQuotaError() && state.items.isNotEmpty()) {
                item(key = "limited") {
                    NoticeBanner(
                        text = buildString {
                            append("История ограничена доступным периодом")
                            state.historyDays?.let { append(": доступны записи за последние $it дн.") }
                            append(". Более старые записи скрыты.")
                        },
                        tone = NoticeTone.WARNING,
                    )
                }
            }
            when {
                state.error != null && state.items.isEmpty() -> item(key = "error") {
                    AppErrorView(
                        error = state.error!!,
                        onRetry = vm::load,
                        title = "Не удалось загрузить историю",
                        modifier = Modifier.fillMaxWidth().heightIn(min = 360.dp),
                    )
                }
                state.loading && state.items.isEmpty() -> item(key = "loading") {
                    SkeletonCardList(count = 4, showHeader = false)
                }
                state.items.isEmpty() -> item(key = "empty") {
                    Column(
                        modifier = Modifier.fillMaxWidth().padding(top = Space.x8),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.History,
                            contentDescription = null,
                            tint = colors.primary,
                            modifier = Modifier.size(48.dp),
                        )
                        Spacer(Modifier.height(12.dp))
                        Text(
                            text = if (state.hasActiveFilters) "Ничего не найдено" else "История пока пуста",
                            style = MaterialTheme.typography.titleMedium,
                            color = colors.onSurface,
                        )
                        Spacer(Modifier.height(6.dp))
                        Text(
                            text = if (state.hasActiveFilters) {
                                "Попробуй изменить фильтры, период или поисковый запрос."
                            } else {
                                "Здесь появятся занятия с тьютором, решённые задания и диагностики. Начни с задания из каталога или диагностики."
                            },
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurfaceVariant,
                            modifier = Modifier.padding(horizontal = Space.x4),
                        )
                        if (state.hasActiveFilters) {
                            Spacer(Modifier.height(12.dp))
                            SecondaryButton(text = "Сбросить фильтры", onClick = vm::resetFilters)
                        }
                    }
                }
                else -> {
                    items(state.items, key = { it.type.apiValue + ":" + it.id }) { item ->
                        HistoryRow(item = item, onClick = { onOpenDetail(item.type, item.id) })
                    }
                    if (state.error != null) {
                        item(key = "inline-error") {
                            AppInlineError(
                                message = state.error!!.userMessage,
                                onRetry = vm::load,
                            )
                        }
                    }
                    if (state.loadingMore) {
                        item(key = "more-loading") {
                            Box(modifier = Modifier.fillMaxWidth().padding(vertical = 12.dp), contentAlignment = Alignment.Center) {
                                CircularProgressIndicator(color = colors.primary, strokeWidth = 2.dp, modifier = Modifier.size(24.dp))
                            }
                        }
                    } else if (state.hasMore) {
                        item(key = "more") {
                            SecondaryButton(
                                text = "Показать ещё",
                                onClick = vm::loadMore,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun HistoryFilterCard(
    state: HistoryUiState,
    onType: (HistoryType?) -> Unit,
    onResult: (String?) -> Unit,
    onDays: (Int?) -> Unit,
    onSearch: (String) -> Unit,
    onSearchNow: () -> Unit,
    onClearSearch: () -> Unit,
) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth()) {
        ExamTextField(
            value = state.searchInput,
            onValueChange = onSearch,
            placeholder = "Поиск по заданиям и темам",
            leadingIcon = Icons.Rounded.Search,
            singleLine = true,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { onSearchNow() }),
            trailingIcon = if (state.searchInput.isNotEmpty()) {
                {
                    EtIconButton(
                        icon = Icons.Rounded.Close,
                        contentDescription = "Очистить поиск",
                        onClick = onClearSearch,
                        tint = colors.onSurfaceVariant,
                    )
                }
            } else null,
        )
        Spacer(Modifier.height(8.dp))
        FilterGroupLabel("ТИП ЗАПИСИ")
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(Space.x2),
            verticalArrangement = Arrangement.spacedBy(0.dp),
        ) {
            FilterPill(text = "Все", selected = state.type == null, onClick = { onType(null) })
            HistoryType.entries.forEach { type ->
                FilterPill(
                    text = type.label,
                    selected = state.type == type,
                    onClick = { onType(type) },
                    icon = historyTypeIcon(type),
                )
            }
        }
        Spacer(Modifier.height(4.dp))
        FilterGroupLabel("РЕЗУЛЬТАТ")
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
            FilterPill(text = "Любой", selected = state.result == null, onClick = { onResult(null) })
            historyResultOptions(state.type).forEach { (value, label) ->
                FilterPill(text = label, selected = state.result == value, onClick = { onResult(value) })
            }
        }
        Spacer(Modifier.height(4.dp))
        FilterGroupLabel("ПЕРИОД")
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
            FilterPill(text = "За всё время", selected = state.days == null, onClick = { onDays(null) })
            listOf(7, 30, 90).forEach { days ->
                FilterPill(text = "$days дней", selected = state.days == days, onClick = { onDays(days) })
            }
        }
    }
}

@Composable
private fun FilterGroupLabel(text: String) {
    Text(
        text = text,
        style = MaterialTheme.typography.labelSmall,
        color = ExamTheme.colors.muted,
        modifier = Modifier.padding(top = 4.dp, bottom = 2.dp),
    )
}

private fun AppError?.isQuotaError(): Boolean {
    val api = this as? AppError.Api ?: return false
    return api.code == "quota_exceeded" || api.code == "cost_limit_reached"
}

private fun resultTone(item: HistoryItem): StatusTone {
    val result = item.result
    return when {
        item.isCorrect == true -> StatusTone.SUCCESS
        item.isCorrect == false -> StatusTone.ERROR
        result == "solved" || result == "completed" || result == "correct" -> StatusTone.SUCCESS
        result == "incorrect" || result == "abandoned" -> StatusTone.WARNING
        result == "solution_shown" || result == "partial" -> StatusTone.ACCENT
        result == "in_progress" -> StatusTone.INFO
        else -> StatusTone.NEUTRAL
    }
}

@Composable
private fun HistoryRow(item: HistoryItem, onClick: () -> Unit) {
    val colors = ExamTheme.colors
    val whenText = DateText.formatDateTime(item.lastActivityAt ?: item.createdAt).ifBlank { DateText.formatDateFromIso(item.createdAt) }
    ExamCard(modifier = Modifier.fillMaxWidth(), onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusPill(
                text = item.type.label,
                tone = historyTypeTone(item.type),
                icon = historyTypeIcon(item.type),
            )
            Spacer(Modifier.weight(1f))
            if (whenText.isNotBlank()) {
                Text(
                    text = whenText,
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                )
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
            Spacer(Modifier.height(3.dp))
            Text(
                text = item.topicTitle,
                style = MaterialTheme.typography.bodySmall,
                color = colors.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
        if (item.preview.isNotBlank() && item.preview != item.title) {
            Spacer(Modifier.height(4.dp))
            Text(
                text = item.preview,
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            val label = item.resultLabel.ifBlank {
                when (item.type) {
                    HistoryType.DIAGNOSTIC -> item.readinessPercent?.let { "Готовность $it%" } ?: ""
                    HistoryType.TUTOR_SESSION -> item.status?.let { if (it == "solved") "Решено" else if (it == "solution_shown") "Разбор" else "В процессе" } ?: ""
                    HistoryType.TASK_ATTEMPT -> item.status.orEmpty()
                }
            }
            if (label.isNotBlank()) {
                StatusPill(text = label, tone = resultTone(item))
            }
            if (item.type == HistoryType.TUTOR_SESSION && item.hintsUsed > 0) {
                Spacer(Modifier.width(6.dp))
                Text(
                    text = "подсказок: ${item.hintsUsed}",
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                )
            }
            if (item.type == HistoryType.DIAGNOSTIC && item.answeredCount > 0) {
                Spacer(Modifier.width(6.dp))
                Text(
                    text = "ответов: ${item.answeredCount}",
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                )
            }
            Spacer(Modifier.weight(1f))
            val duration = humanDuration(item.durationMs)
            if (duration.isNotBlank()) {
                Text(
                    text = duration,
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                )
                Spacer(Modifier.width(2.dp))
            }
            Icon(
                imageVector = Icons.Rounded.ChevronRight,
                contentDescription = "Открыть запись",
                tint = colors.muted,
                modifier = Modifier.size(20.dp),
            )
        }
    }
}
