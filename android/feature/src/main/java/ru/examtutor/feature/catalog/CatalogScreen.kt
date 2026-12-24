package ru.examtutor.feature.catalog

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Functions
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.SearchOff
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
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
import ru.examtutor.core.design.EmptyState
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.core.markdown.LatexPlain
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.Task
import ru.examtutor.domain.model.TaskFilter
import ru.examtutor.domain.model.TaskType
import ru.examtutor.domain.model.Topic
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.domain.repository.CatalogRepository
import ru.examtutor.domain.util.TaskLabels
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.MainScaffold
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.navigation.MainTab
import javax.inject.Inject

data class CatalogState(
    val loading: Boolean = true,
    val refreshing: Boolean = false,
    val searching: Boolean = false,
    val loadingMore: Boolean = false,
    val examType: ExamType = ExamType.OGE,
    val topics: List<Topic> = emptyList(),
    val query: String = "",
    val topicId: Int? = null,
    val difficulty: Int? = null,
    val examNumber: Int? = null,
    val taskType: TaskType? = null,
    val tasks: List<Task> = emptyList(),
    val total: Int = 0,
    val page: Int = 1,
    val pages: Int = 0,
    val error: AppError? = null,
    val refreshError: String? = null,
    val loadMoreError: String? = null,
) {
    val activeFilterCount: Int
        get() = listOfNotNull(topicId, difficulty, examNumber, taskType).size
    val hasMore: Boolean get() = page < pages
    val hasAnyFilter: Boolean get() = activeFilterCount > 0 || query.isNotBlank()
}

@HiltViewModel
class CatalogViewModel @Inject constructor(
    private val catalogRepository: CatalogRepository,
    private val authRepository: AuthRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(CatalogState())
    val state: StateFlow<CatalogState> = _state.asStateFlow()

    private var searchJob: Job? = null
    private var requestId = 0

    init { bootstrap() }

    private fun bootstrap() {
        viewModelScope.launch {
            val me = runCatching { authRepository.me() }.getOrNull()
            val exam = (me as? AppResult.Success)?.data?.profile?.examType ?: ExamType.OGE
            _state.update { it.copy(examType = exam) }
            loadTopics(exam)
            reload()
        }
    }

    private fun loadTopics(exam: ExamType) {
        viewModelScope.launch {
            when (val result = catalogRepository.topics(exam)) {
                is AppResult.Success -> _state.update { current ->
                    if (current.examType == exam) current.copy(topics = result.data) else current
                }
                is AppResult.Failure -> Unit
            }
        }
    }

    private fun filter(page: Int): TaskFilter = _state.value.let { s ->
        TaskFilter(
            examType = s.examType,
            subjectCode = "math",
            topicId = s.topicId,
            difficulty = s.difficulty,
            examNumber = s.examNumber,
            taskType = s.taskType,
            search = s.query.trim().takeIf { it.isNotEmpty() },
            page = page,
            size = 20,
        )
    }

    private fun reload(showRefresh: Boolean = false, fromSearch: Boolean = false) {
        val id = ++requestId
        _state.update { s ->
            when {
                showRefresh -> s.copy(refreshing = true, error = null, refreshError = null, loadMoreError = null)
                s.tasks.isEmpty() -> s.copy(loading = true, searching = false, error = null, loadMoreError = null)
                else -> s.copy(searching = fromSearch, loading = false, refreshError = null, loadMoreError = null)
            }
        }
        viewModelScope.launch {
            val result = catalogRepository.tasks(filter(1))
            if (id != requestId) return@launch
            when (result) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        loading = false,
                        refreshing = false,
                        searching = false,
                        tasks = result.data.items,
                        total = result.data.total,
                        page = result.data.page,
                        pages = result.data.pages,
                        error = null,
                        refreshError = null,
                        loadMoreError = null,
                    )
                }
                is AppResult.Failure -> _state.update {
                    if (it.tasks.isEmpty()) {
                        it.copy(loading = false, refreshing = false, searching = false, error = result.error)
                    } else {
                        it.copy(refreshing = false, searching = false, refreshError = result.error.userMessage)
                    }
                }
            }
        }
    }

    fun onQueryChange(value: String) {
        val trimmed = value.take(100)
        _state.update { it.copy(query = trimmed) }
        searchJob?.cancel()
        searchJob = viewModelScope.launch {
            delay(350)
            reload(fromSearch = true)
        }
    }

    fun clearQuery() {
        searchJob?.cancel()
        if (_state.value.query.isEmpty()) return
        _state.update { it.copy(query = "") }
        reload()
    }

    fun submitSearch() {
        searchJob?.cancel()
        reload()
    }

    fun setExam(exam: ExamType) {
        if (_state.value.examType == exam) return
        searchJob?.cancel()
        _state.update {
            it.copy(
                examType = exam,
                topicId = null,
                examNumber = null,
                difficulty = null,
                taskType = null,
                topics = emptyList(),
                tasks = emptyList(),
                page = 1,
                pages = 0,
                total = 0,
                error = null,
                refreshError = null,
                loadMoreError = null,
            )
        }
        loadTopics(exam)
        reload()
    }

    fun applyFilters(topicId: Int?, difficulty: Int?, examNumber: Int?, taskType: TaskType?) {
        searchJob?.cancel()
        _state.update {
            it.copy(
                topicId = topicId,
                difficulty = difficulty,
                examNumber = examNumber,
                taskType = taskType,
                tasks = emptyList(),
                page = 1,
                pages = 0,
                total = 0,
                error = null,
                refreshError = null,
                loadMoreError = null,
            )
        }
        reload()
    }

    fun resetFilters() {
        applyFilters(null, null, null, null)
    }

    fun resetAll() {
        searchJob?.cancel()
        _state.update {
            it.copy(
                query = "",
                topicId = null,
                difficulty = null,
                examNumber = null,
                taskType = null,
                tasks = emptyList(),
                page = 1,
                pages = 0,
                total = 0,
                error = null,
                refreshError = null,
                loadMoreError = null,
            )
        }
        reload()
    }

    fun refresh() {
        if (_state.value.refreshing || _state.value.loadingMore) return
        reload(showRefresh = true)
    }

    fun retry() {
        if (_state.value.tasks.isEmpty()) reload() else reload(showRefresh = true)
    }

    fun loadMore() {
        val s = _state.value
        if (s.loading || s.refreshing || s.searching || s.loadingMore || !s.hasMore) return
        val nextPage = s.page + 1
        val id = requestId
        _state.update { it.copy(loadingMore = true, loadMoreError = null) }
        viewModelScope.launch {
            val result = catalogRepository.tasks(filter(nextPage))
            if (id != requestId) {
                _state.update { it.copy(loadingMore = false) }
                return@launch
            }
            when (result) {
                is AppResult.Success -> _state.update { current ->
                    val existing = current.tasks.map { it.id }.toSet()
                    current.copy(
                        loadingMore = false,
                        tasks = current.tasks + result.data.items.filter { it.id !in existing },
                        total = result.data.total,
                        page = result.data.page,
                        pages = result.data.pages,
                        loadMoreError = null,
                    )
                }
                is AppResult.Failure -> _state.update {
                    it.copy(loadingMore = false, loadMoreError = result.error.userMessage)
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun CatalogScreen(
    onTab: (MainTab) -> Unit,
    onOpenTask: (String) -> Unit,
) {
    val vm: CatalogViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var showFilters by remember { mutableStateOf(false) }
    val listState = rememberLazyListState()

    val shouldLoadMore by remember {
        derivedStateOf {
            val info = listState.layoutInfo
            val last = info.visibleItemsInfo.lastOrNull()?.index ?: 0
            info.totalItemsCount > 0 && last >= info.totalItemsCount - 4
        }
    }
    LaunchedEffect(shouldLoadMore) {
        if (shouldLoadMore && !state.loading && !state.error.isNotNull()) vm.loadMore()
    }

    MainScaffold(current = MainTab.CATALOG, onSelect = onTab) { padding ->
        Column(Modifier.fillMaxSize().padding(padding)) {
            ScreenHeader(
                title = "Каталог заданий",
                subtitle = "Проверенные задачи по математике. Формулы — в условии, разбор — с тьютором.",
            )
            Column(Modifier.fillMaxWidth().padding(horizontal = Space.x4)) {
                ExamTextField(
                    value = state.query,
                    onValueChange = vm::onQueryChange,
                    placeholder = "Поиск по условию или теме",
                    leadingIcon = Icons.Rounded.Search,
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Text, imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { vm.submitSearch() }),
                    trailingIcon = {
                        if (state.searching) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(18.dp).padding(end = 12.dp),
                                strokeWidth = 2.dp,
                                color = colors.primary,
                            )
                        } else if (state.query.isNotEmpty()) {
                            EtIconButton(
                                icon = Icons.Rounded.Close,
                                contentDescription = "Очистить поиск",
                                onClick = vm::clearQuery,
                                tint = colors.onSurfaceVariant,
                            )
                        }
                    },
                )
                Spacer(Modifier.height(Space.x1))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(Space.x2),
                    verticalArrangement = Arrangement.spacedBy(0.dp),
                ) {
                    FilterPill(
                        text = "ОГЭ",
                        selected = state.examType == ExamType.OGE,
                        onClick = { vm.setExam(ExamType.OGE) },
                    )
                    FilterPill(
                        text = "ЕГЭ · профиль",
                        selected = state.examType == ExamType.EGE,
                        onClick = { vm.setExam(ExamType.EGE) },
                    )
                    FilterPill(
                        text = if (state.activeFilterCount > 0) "Фильтры (${state.activeFilterCount})" else "Фильтры",
                        selected = state.activeFilterCount > 0,
                        onClick = { showFilters = true },
                        icon = Icons.Rounded.Tune,
                    )
                    if (state.activeFilterCount > 0) {
                        Box(Modifier.height(48.dp), contentAlignment = Alignment.Center) {
                            EtTextButton(text = "Сбросить", onClick = vm::resetFilters)
                        }
                    }
                }
                Spacer(Modifier.height(Space.x1))
            }

            PullToRefreshBox(
                isRefreshing = state.refreshing,
                onRefresh = vm::refresh,
                modifier = Modifier.fillMaxWidth().weight(1f),
            ) {
                when {
                    state.loading && state.tasks.isEmpty() -> Column(Modifier.fillMaxSize().padding(top = Space.x3)) {
                        SkeletonCardList(count = 4, showHeader = false)
                    }

                    state.error != null && state.tasks.isEmpty() -> Column(
                        modifier = Modifier.fillMaxSize().padding(horizontal = Space.x4),
                        verticalArrangement = Arrangement.Center,
                    ) {
                        AppErrorView(
                            error = state.error!!,
                            onRetry = vm::retry,
                            title = "Не удалось загрузить задания",
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }

                    state.tasks.isEmpty() -> Column(
                        modifier = Modifier.fillMaxSize().padding(horizontal = Space.x4),
                        verticalArrangement = Arrangement.Center,
                    ) {
                        EmptyState(
                            icon = Icons.Rounded.SearchOff,
                            title = "Ничего не найдено",
                            body = if (state.hasAnyFilter) {
                                "Попробуй изменить запрос или сбросить фильтры — в каталоге точно есть подходящие задания."
                            } else {
                                "В каталоге пока нет заданий для этого экзамена. Попробуй другой экзамен или загляни позже."
                            },
                            primaryLabel = if (state.hasAnyFilter) "Сбросить фильтры и поиск" else "Повторить",
                            onPrimary = if (state.hasAnyFilter) vm::resetAll else vm::retry,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }

                    else -> LazyColumn(
                        state = listState,
                        modifier = Modifier.fillMaxSize(),
                        contentPadding = PaddingValues(top = Space.x2, bottom = Space.x6),
                    ) {
                        if (state.refreshError != null) {
                            item {
                                AppInlineError(
                                    message = state.refreshError.orEmpty(),
                                    onRetry = vm::refresh,
                                    modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x1),
                                )
                            }
                        }
                        item {
                            Row(
                                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4, vertical = Space.x2),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    text = "Найдено ${state.total} ${ru.examtutor.domain.util.ReadinessText.plural(state.total, "задание", "задания", "заданий")}",
                                    style = MaterialTheme.typography.labelMedium,
                                    color = colors.muted,
                                )
                                Spacer(Modifier.weight(1f))
                                Text(
                                    text = if (state.examType == ExamType.OGE) "ОГЭ · Математика" else "ЕГЭ · Профиль",
                                    style = MaterialTheme.typography.labelMedium,
                                    color = colors.muted,
                                )
                            }
                        }
                        items(state.tasks, key = { it.id }) { task ->
                            CatalogCard(
                                task = task,
                                onClick = { onOpenTask(task.id) },
                                modifier = Modifier.padding(horizontal = Space.x4, vertical = 6.dp),
                            )
                        }
                        item {
                            Box(
                                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4, vertical = Space.x3),
                                contentAlignment = Alignment.Center,
                            ) {
                                when {
                                    state.loadingMore -> Row(verticalAlignment = Alignment.CenterVertically) {
                                        CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp, color = colors.primary)
                                        Spacer(Modifier.width(8.dp))
                                        Text("Загружаем ещё…", style = MaterialTheme.typography.bodyMedium, color = colors.muted)
                                    }
                                    state.loadMoreError != null -> AppInlineError(
                                        message = state.loadMoreError.orEmpty(),
                                        onRetry = vm::loadMore,
                                        modifier = Modifier.fillMaxWidth(),
                                    )
                                    state.hasMore -> SecondaryButton(
                                        text = "Загрузить ещё",
                                        onClick = vm::loadMore,
                                        modifier = Modifier.fillMaxWidth(),
                                    )
                                    else -> Text(
                                        text = "Это все задания по выбранным фильтрам",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = colors.muted,
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showFilters) {
        FilterSheet(
            examType = state.examType,
            topics = state.topics,
            topicId = state.topicId,
            difficulty = state.difficulty,
            examNumber = state.examNumber,
            taskType = state.taskType,
            onDismiss = { showFilters = false },
            onApply = { topicId, difficulty, examNumber, taskType ->
                showFilters = false
                vm.applyFilters(topicId, difficulty, examNumber, taskType)
            },
            onReset = {
                showFilters = false
                vm.resetFilters()
            },
        )
    }
}

private fun AppError?.isNotNull(): Boolean = this != null

@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
private fun FilterSheet(
    examType: ExamType,
    topics: List<Topic>,
    topicId: Int?,
    difficulty: Int?,
    examNumber: Int?,
    taskType: TaskType?,
    onDismiss: () -> Unit,
    onApply: (Int?, Int?, Int?, TaskType?) -> Unit,
    onReset: () -> Unit,
) {
    val colors = ExamTheme.colors
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var selectedTopic by remember { mutableStateOf(topicId) }
    var selectedDifficulty by remember { mutableStateOf(difficulty) }
    var selectedType by remember { mutableStateOf(taskType) }
    var numberText by remember { mutableStateOf(examNumber?.toString() ?: "") }
    val numberError = when {
        numberText.isBlank() -> null
        numberText.toIntOrNull() == null -> "Введи число, например 6"
        numberText.toInt() !in 1..25 -> "Номер задания — от 1 до 25"
        else -> null
    }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
        containerColor = colors.surface,
        shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
        dragHandle = null,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = Space.x4),
        ) {
            Spacer(Modifier.height(Space.x4))
            Box(
                modifier = Modifier
                    .align(Alignment.CenterHorizontally)
                    .width(40.dp)
                    .height(4.dp)
                    .background(colors.outlineVariant, RoundedCornerShape(999.dp)),
            )
            Spacer(Modifier.height(Space.x4))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "Фильтры",
                    style = MaterialTheme.typography.headlineSmall,
                    color = colors.onSurface,
                    modifier = Modifier.weight(1f),
                )
                EtTextButton(text = "Сбросить", onClick = { selectedTopic = null; selectedDifficulty = null; selectedType = null; numberText = "" })
            }
            Text(
                text = if (examType == ExamType.OGE) "ОГЭ · Математика" else "ЕГЭ · Профиль",
                style = MaterialTheme.typography.labelMedium,
                color = colors.muted,
            )
            Spacer(Modifier.height(Space.x4))

            Text("Тема", style = MaterialTheme.typography.titleSmall, color = colors.onSurface)
            Spacer(Modifier.height(Space.x1))
            if (topics.isEmpty()) {
                Text("Темы загружаются. Можно выбрать сложность и тип задания.", style = MaterialTheme.typography.bodySmall, color = colors.muted)
            } else {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(Space.x2),
                    verticalArrangement = Arrangement.spacedBy(0.dp),
                ) {
                    FilterPill(text = "Все темы", selected = selectedTopic == null, onClick = { selectedTopic = null })
                    topics.forEach { topic ->
                        FilterPill(
                            text = topic.title,
                            selected = selectedTopic == topic.id,
                            onClick = { selectedTopic = topic.id },
                        )
                    }
                }
            }
            Spacer(Modifier.height(Space.x4))

            Text("Сложность", style = MaterialTheme.typography.titleSmall, color = colors.onSurface)
            Spacer(Modifier.height(Space.x1))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                FilterPill(text = "Любая", selected = selectedDifficulty == null, onClick = { selectedDifficulty = null })
                (1..5).forEach { value ->
                    FilterPill(
                        text = "$value",
                        selected = selectedDifficulty == value,
                        onClick = { selectedDifficulty = value },
                    )
                }
            }
            Spacer(Modifier.height(4.dp))
            Text("1–2 — базовая · 3 — средняя · 4–5 — высокая", style = MaterialTheme.typography.bodySmall, color = colors.muted)
            Spacer(Modifier.height(Space.x4))

            Text("Тип задания", style = MaterialTheme.typography.titleSmall, color = colors.onSurface)
            Spacer(Modifier.height(Space.x1))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                FilterPill(text = "Все типы", selected = selectedType == null, onClick = { selectedType = null })
                TaskType.entries.filter { it != TaskType.UNKNOWN }.forEach { type ->
                    FilterPill(
                        text = type.label,
                        selected = selectedType == type,
                        onClick = { selectedType = type },
                    )
                }
            }
            Spacer(Modifier.height(Space.x4))

            Text("Номер задания", style = MaterialTheme.typography.titleSmall, color = colors.onSurface)
            Spacer(Modifier.height(Space.x1))
            ExamTextField(
                value = numberText,
                onValueChange = { value -> numberText = value.filter { it.isDigit() }.take(2) },
                placeholder = "Например, 6",
                error = numberError,
                helper = if (numberError == null) "Оставь пустым, чтобы не ограничивать номер" else null,
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
            )
            Spacer(Modifier.height(Space.x5))

            Row(horizontalArrangement = Arrangement.spacedBy(Space.x3), verticalAlignment = Alignment.CenterVertically) {
                SecondaryButton(
                    text = "Сбросить",
                    onClick = onReset,
                    modifier = Modifier.weight(1f),
                )
                PrimaryButton(
                    text = "Показать",
                    onClick = {
                        onApply(
                            selectedTopic,
                            selectedDifficulty,
                            if (numberText.isBlank()) null else numberText.toIntOrNull(),
                            selectedType,
                        )
                    },
                    enabled = numberError == null,
                    modifier = Modifier.weight(1.4f),
                )
            }
            Spacer(Modifier.height(Space.x4))
            Spacer(Modifier.navigationBarsPadding())
            Spacer(Modifier.height(Space.x2))
        }
    }
}

@Composable
private fun CatalogCard(task: Task, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val colors = ExamTheme.colors
    Surface(
        onClick = onClick,
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = colors.surface,
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                PillTag(
                    text = "№ ${task.examNumber}",
                    containerColor = colors.primaryContainer,
                    contentColor = colors.onPrimaryContainer,
                )
                Spacer(Modifier.width(6.dp))
                PillTag(
                    text = TaskLabels.difficultyLabel(task.difficulty),
                    containerColor = when (task.difficulty) {
                        1, 2 -> colors.successContainer
                        3 -> colors.primaryContainer
                        else -> colors.accentContainer
                    },
                    contentColor = when (task.difficulty) {
                        1, 2 -> colors.onSuccessContainer
                        3 -> colors.onPrimaryContainer
                        else -> colors.onAccentContainer
                    },
                )
                Spacer(Modifier.weight(1f))
                Text(
                    text = task.examType.label,
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                )
            }
            Spacer(Modifier.height(10.dp))
            Text(
                text = task.topic.title,
                style = MaterialTheme.typography.labelLarge,
                color = colors.primary,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = LatexPlain.toPlain(task.statement),
                style = MaterialTheme.typography.bodyLarge,
                color = colors.onSurface,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                PillTag(text = task.taskType.label)
                if (task.hasFormula) {
                    Spacer(Modifier.width(6.dp))
                    PillTag(
                        text = "С формулами",
                        icon = Icons.Rounded.Functions,
                        containerColor = colors.surfaceVariant,
                        contentColor = colors.onSurfaceVariant,
                    )
                }
                Spacer(Modifier.weight(1f))
                Icon(Icons.Rounded.ChevronRight, contentDescription = null, tint = colors.muted, modifier = Modifier.size(20.dp))
            }
            Spacer(Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Description, contentDescription = null, tint = colors.muted, modifier = Modifier.size(13.dp))
                Spacer(Modifier.width(4.dp))
                Text(
                    text = task.source.label.ifBlank { "ЭкзамТьютор" },
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.muted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}
