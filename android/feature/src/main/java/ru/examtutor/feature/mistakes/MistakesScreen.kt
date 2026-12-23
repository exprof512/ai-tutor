package ru.examtutor.feature.mistakes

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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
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
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.core.math.MathText
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.MistakeItem
import ru.examtutor.domain.repository.HistoryRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.StatusPill
import ru.examtutor.feature.components.StatusTone
import javax.inject.Inject

enum class MistakesFilter(val label: String) {
    OPEN("Открытые"),
    ALL("Все"),
    RESOLVED("Исправленные"),
}

data class MistakesUiState(
    val loading: Boolean = true,
    val error: AppError? = null,
    val all: List<MistakeItem> = emptyList(),
    val filter: MistakesFilter = MistakesFilter.OPEN,
    val resolvingIds: Set<String> = emptySet(),
    val actionError: String? = null,
) {
    val visible: List<MistakeItem>
        get() = when (filter) {
            MistakesFilter.OPEN -> all.filter { it.isOpen }
            MistakesFilter.RESOLVED -> all.filter { !it.isOpen }
            MistakesFilter.ALL -> all
        }
    val openCount: Int get() = all.count { it.isOpen }
    val resolvedCount: Int get() = all.count { !it.isOpen }
}

@HiltViewModel
class MistakesViewModel @Inject constructor(
    private val repository: HistoryRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(MistakesUiState())
    val state: StateFlow<MistakesUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        _state.update { it.copy(loading = it.all.isEmpty(), error = null, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.mistakes()) {
                is AppResult.Success -> _state.update { it.copy(loading = false, all = result.data, error = null) }
                is AppResult.Failure -> _state.update {
                    it.copy(loading = false, error = if (it.all.isEmpty()) result.error else null, actionError = if (it.all.isEmpty()) null else result.error.userMessage)
                }
            }
        }
    }

    fun setFilter(filter: MistakesFilter) {
        _state.update { it.copy(filter = filter, actionError = null) }
    }

    fun resolve(item: MistakeItem) {
        if (item.id in _state.value.resolvingIds) return
        _state.update { it.copy(resolvingIds = it.resolvingIds + item.id, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.resolveMistake(item.id)) {
                is AppResult.Success -> {
                    _state.update { state ->
                        state.copy(
                            resolvingIds = state.resolvingIds - item.id,
                            all = state.all.map { if (it.id == item.id) it.copy(resolved = true, status = "resolved") else it },
                        )
                    }
                }
                is AppResult.Failure -> _state.update {
                    it.copy(resolvingIds = it.resolvingIds - item.id, actionError = result.error.userMessage)
                }
            }
        }
    }

    fun clearActionError() = _state.update { it.copy(actionError = null) }
}

@Composable
fun MistakesScreen(
    onBack: () -> Unit,
    onOpenTask: (String) -> Unit,
) {
    val vm: MistakesViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    val visible = state.visible

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        EtTopBar(
            title = "Мои ошибки",
            subtitle = if (state.all.isNotEmpty()) {
                "Открытых: ${state.openCount} · исправлено: ${state.resolvedCount}"
            } else {
                "Темы, где стоит закрепить навык"
            },
            onBack = onBack,
            actions = {
                EtIconButton(
                    icon = Icons.Rounded.Refresh,
                    contentDescription = "Обновить список ошибок",
                    onClick = vm::load,
                    enabled = !state.loading,
                )
            },
        )
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
            verticalArrangement = Arrangement.spacedBy(Space.x3),
        ) {
            item(key = "filters") {
                Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                    MistakesFilter.entries.forEach { filter ->
                        val count = when (filter) {
                            MistakesFilter.OPEN -> state.openCount
                            MistakesFilter.RESOLVED -> state.resolvedCount
                            MistakesFilter.ALL -> state.all.size
                        }
                        FilterPill(
                            text = "${filter.label} ($count)",
                            selected = state.filter == filter,
                            onClick = { vm.setFilter(filter) },
                        )
                    }
                }
            }
            if (state.actionError != null) {
                item(key = "action-error") {
                    AppInlineError(
                        message = state.actionError.orEmpty(),
                        onRetry = vm::clearActionError,
                        retryLabel = "Скрыть",
                    )
                }
            }
            when {
                state.loading && state.all.isEmpty() -> item(key = "loading") { SkeletonCardList(count = 3, showHeader = false) }
                state.error != null && state.all.isEmpty() -> item(key = "error") {
                    AppErrorView(
                        error = state.error!!,
                        onRetry = vm::load,
                        title = "Не удалось загрузить ошибки",
                        modifier = Modifier.fillMaxWidth().heightIn(min = 360.dp),
                    )
                }
                visible.isEmpty() -> item(key = "empty") {
                    Column(
                        modifier = Modifier.fillMaxWidth().padding(top = Space.x8),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Box(
                            modifier = Modifier.size(88.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.ErrorOutline,
                                contentDescription = null,
                                tint = colors.primary,
                                modifier = Modifier.size(44.dp),
                            )
                        }
                        Text(
                            text = when (state.filter) {
                                MistakesFilter.OPEN -> if (state.all.isEmpty()) "Ошибок пока нет" else "Открытых ошибок нет"
                                MistakesFilter.RESOLVED -> "Исправленных пока нет"
                                MistakesFilter.ALL -> "Ошибок пока нет"
                            },
                            style = MaterialTheme.typography.titleMedium,
                            color = colors.onSurface,
                        )
                        Spacer(Modifier.height(6.dp))
                        Text(
                            text = when (state.filter) {
                                MistakesFilter.RESOLVED -> "Реши задание с ошибкой и отметь её исправленной — она появится здесь."
                                else -> "Ошибки собираются из неверных попыток. Решай задания и разбирай их с тьютором, чтобы закрывать пробелы."
                            },
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurfaceVariant,
                            modifier = Modifier.padding(horizontal = Space.x4),
                        )
                    }
                }
                else -> items(visible, key = { it.id }) { item ->
                    MistakeCard(
                        item = item,
                        resolving = item.id in state.resolvingIds,
                        onOpenTask = { onOpenTask(item.taskId) },
                        onResolve = { vm.resolve(item) },
                    )
                }
            }
        }
    }
}

@Composable
private fun MistakeCard(
    item: MistakeItem,
    resolving: Boolean,
    onOpenTask: () -> Unit,
    onResolve: () -> Unit,
) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusPill(
                text = if (item.isOpen) "Нужно повторить" else "Исправлено",
                tone = if (item.isOpen) StatusTone.ACCENT else StatusTone.SUCCESS,
            )
            Spacer(Modifier.weight(1f))
            DateText.formatDateTime(item.lastAttemptAt ?: item.resolvedAt).takeIf { it.isNotBlank() }?.let {
                Text(text = it, style = MaterialTheme.typography.labelSmall, color = colors.muted)
            }
        }
        Spacer(Modifier.height(8.dp))
        MathText(
            text = item.statementPreview.ifBlank { item.statement }.ifBlank { "Задание" },
            style = MaterialTheme.typography.titleMedium,
            color = colors.onSurface,
        )
        if (item.topicTitle.isNotBlank()) {
            Spacer(Modifier.height(4.dp))
            Text(text = item.topicTitle, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
        }
        Spacer(Modifier.height(8.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            StatusPill(text = item.errorTypeLabel, tone = StatusTone.WARNING)
            StatusPill(text = "Ошибок: ${item.wrongCount.coerceAtLeast(1)}")
            StatusPill(text = "Попыток: ${item.attemptsCount}")
        }
        if (item.recommendedAction.isNotBlank()) {
            Spacer(Modifier.height(8.dp))
            Text(
                text = item.recommendedAction,
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
        }
        Spacer(Modifier.height(10.dp))
        if (item.taskId.isNotBlank()) {
            SecondaryButton(
                text = "Повторить задание",
                onClick = onOpenTask,
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (item.isOpen && item.id.isNotBlank()) {
            Spacer(Modifier.height(2.dp))
            EtTextButton(
                text = "Отметить исправленной",
                onClick = onResolve,
                enabled = !resolving,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Suppress("unused")
private fun unusedResolving(state: MistakesUiState): Boolean = state.resolvingIds.isEmpty()
