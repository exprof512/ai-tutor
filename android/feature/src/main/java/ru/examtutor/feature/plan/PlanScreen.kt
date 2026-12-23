package ru.examtutor.feature.plan

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.Map
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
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
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EmptyState
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SectionTitle
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.PlanItem
import ru.examtutor.domain.model.PlanItemStatus
import ru.examtutor.domain.model.Profile
import ru.examtutor.domain.model.ReadinessStatus
import ru.examtutor.domain.model.StudyPlan
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.domain.repository.PlanRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.MainScaffold
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.navigation.MainTab
import javax.inject.Inject

data class PlanState(
    val loading: Boolean = true,
    val loaded: Boolean = false,
    val refreshing: Boolean = false,
    val refreshingPlan: Boolean = false,
    val plan: StudyPlan? = null,
    val profile: Profile? = null,
    val error: AppError? = null,
    val refreshError: String? = null,
)

@HiltViewModel
class PlanViewModel @Inject constructor(
    private val planRepository: PlanRepository,
    private val authRepository: AuthRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(PlanState())
    val state: StateFlow<PlanState> = _state.asStateFlow()
    private val _messages = Channel<String>(Channel.BUFFERED)
    val messages = _messages.receiveAsFlow()
    private var lastLoadAt = 0L

    init { load() }

    fun retry() = load()

    fun refresh() {
        val now = android.os.SystemClock.elapsedRealtime()
        if (_state.value.loading || _state.value.refreshing || _state.value.refreshingPlan) return
        if (now - lastLoadAt < 1200) return
        load(silent = true)
    }

    fun load(silent: Boolean = false) {
        lastLoadAt = android.os.SystemClock.elapsedRealtime()
        viewModelScope.launch {
            _state.update {
                if (silent || it.loaded) it.copy(refreshing = true, refreshError = null)
                else it.copy(loading = true, error = null)
            }
            val (me, planResult) = coroutineScope {
                val meDeferred = async { runCatching { authRepository.me() }.getOrNull() }
                val planDeferred = async { planRepository.getPlan() }
                meDeferred.await() to planDeferred.await()
            }
            val profile = (me as? AppResult.Success)?.data?.profile
            when (planResult) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        loading = false,
                        refreshing = false,
                        loaded = true,
                        plan = planResult.data,
                        profile = profile ?: it.profile,
                        error = null,
                        refreshError = null,
                    )
                }
                is AppResult.Failure -> _state.update {
                    if (it.loaded) it.copy(refreshing = false, refreshError = planResult.error.userMessage)
                    else it.copy(loading = false, refreshing = false, loaded = true, error = planResult.error, profile = profile ?: it.profile)
                }
            }
        }
    }

    fun refreshPlan() {
        if (_state.value.refreshingPlan) return
        _state.update { it.copy(refreshingPlan = true, refreshError = null) }
        viewModelScope.launch {
            when (val result = planRepository.refresh()) {
                is AppResult.Success -> {
                    _state.update {
                        it.copy(
                            refreshingPlan = false,
                            loaded = true,
                            plan = result.data,
                            error = null,
                            profile = it.profile ?: null,
                        )
                    }
                    if (result.data == null) {
                        _messages.send("План пока не готов. Попробуй обновить ещё раз через минуту.")
                    } else {
                        _messages.send("План обновлён")
                    }
                }
                is AppResult.Failure -> {
                    _state.update { it.copy(refreshingPlan = false, refreshError = result.error.userMessage) }
                    _messages.send(result.error.userMessage)
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PlanScreen(
    onTab: (MainTab) -> Unit,
    onOpenTask: (String) -> Unit,
    onOpenDiagnostic: () -> Unit,
) {
    val vm: PlanViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    val snackbarHostState = remember { SnackbarHostState() }

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }
    LaunchedEffect(Unit) {
        vm.messages.collect { message -> snackbarHostState.showSnackbar(message) }
    }

    MainScaffold(current = MainTab.PLAN, onSelect = onTab) { padding ->
        Box(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
            when {
                state.loading && !state.loaded -> Column(Modifier.fillMaxSize()) {
                    ScreenHeader(title = "Твой план", subtitle = "Персональный маршрут подготовки")
                    Spacer(Modifier.height(Space.x4))
                    SkeletonCardList(count = 3, showHeader = false)
                }
                state.error != null && state.plan == null -> Column(
                    Modifier.fillMaxSize().padding(horizontal = Space.x4),
                ) {
                    Spacer(Modifier.height(80.dp))
                    AppErrorView(
                        error = state.error!!,
                        onRetry = vm::retry,
                        title = "Не удалось загрузить план",
                        secondaryLabel = "На главную",
                        onSecondary = { onTab(MainTab.HOME) },
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                else -> PullToRefreshBox(
                    isRefreshing = state.refreshing,
                    onRefresh = vm::refresh,
                    modifier = Modifier.fillMaxSize(),
                ) {
                    if (state.plan == null) {
                        PlanEmpty(
                            profile = state.profile,
                            refreshingPlan = state.refreshingPlan,
                            refreshError = state.refreshError,
                            onOpenDiagnostic = onOpenDiagnostic,
                            onRefreshPlan = vm::refreshPlan,
                            onHome = { onTab(MainTab.HOME) },
                        )
                    } else {
                        PlanContent(
                            plan = state.plan!!,
                            refreshError = state.refreshError,
                            refreshingPlan = state.refreshingPlan,
                            onRefreshPlan = vm::refreshPlan,
                            onOpenTask = onOpenTask,
                            onOpenDiagnostic = onOpenDiagnostic,
                        )
                    }
                }
            }
            SnackbarHost(
                hostState = snackbarHostState,
                modifier = Modifier.align(Alignment.BottomCenter).padding(horizontal = Space.x4, vertical = Space.x2),
            )
        }
    }
}

@Composable
private fun PlanEmpty(
    profile: Profile?,
    refreshingPlan: Boolean,
    refreshError: String?,
    onOpenDiagnostic: () -> Unit,
    onRefreshPlan: () -> Unit,
    onHome: () -> Unit,
) {
    val colors = ExamTheme.colors
    val diagnosticCompleted = profile?.diagnosticCompleted == true
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(bottom = Space.x8),
    ) {
        item {
            ScreenHeader(
                title = "Твой план",
                subtitle = "Персональный маршрут подготовки",
            )
        }
        if (refreshError != null) {
            item {
                AppInlineError(
                    message = refreshError,
                    onRetry = onRefreshPlan,
                    modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x2),
                )
            }
        }
        item {
            EmptyState(
                icon = Icons.Rounded.Map,
                title = if (diagnosticCompleted) "План пока не готов" else "План появится после диагностики",
                body = if (diagnosticCompleted) {
                    "Диагностика уже пройдена. Обнови план — мы пересоберём маршрут по актуальной карте знаний. Если не получится, попробуй через минуту."
                } else {
                    "Она занимает около 15 минут и помогает выбрать, с чего начать. После диагностики мы соберём персональный маршрут: темы, порядок шагов и время на каждый."
                },
                primaryLabel = if (diagnosticCompleted) {
                    if (refreshingPlan) "Обновляем…" else "Обновить план"
                } else {
                    "Пройти диагностику"
                },
                onPrimary = if (diagnosticCompleted) {
                    { if (!refreshingPlan) onRefreshPlan() }
                } else {
                    onOpenDiagnostic
                },
                secondaryLabel = "На главную",
                onSecondary = onHome,
                modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x6),
            )
        }
        item {
            Surface(
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
                shape = RoundedCornerShape(16.dp),
                color = colors.surfaceVariant,
            ) {
                Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.AutoAwesome, contentDescription = null, tint = colors.secondary, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(
                        "План не просто список: после каждой попытки он пересчитывается — закрытые темы уходят вниз, а ошибки возвращаются в работу.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

@Composable
private fun PlanContent(
    plan: StudyPlan,
    refreshError: String?,
    refreshingPlan: Boolean,
    onRefreshPlan: () -> Unit,
    onOpenTask: (String) -> Unit,
    onOpenDiagnostic: () -> Unit,
) {
    val colors = ExamTheme.colors
    val nextId = plan.nextItem?.id
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(bottom = Space.x8),
    ) {
        item {
            ScreenHeader(
                title = "Твой план",
                subtitle = "${plan.examType.label} · цель ${plan.targetScore} ${if (plan.examType == ExamType.OGE) "балл" else "баллов"} · ${plan.dailyMinutes} мин в день",
                trailing = {
                    Surface(
                        onClick = { if (!refreshingPlan) onRefreshPlan() },
                        enabled = !refreshingPlan,
                        shape = CircleShape,
                        color = colors.surface,
                        border = BorderStroke(1.dp, colors.outlineVariant),
                        modifier = Modifier.size(48.dp),
                    ) {
                        Box(contentAlignment = Alignment.Center) {
                            if (refreshingPlan) {
                                CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp, color = colors.primary)
                            } else {
                                Icon(Icons.Rounded.Refresh, contentDescription = "Обновить план", tint = colors.onSurfaceVariant, modifier = Modifier.size(22.dp))
                            }
                        }
                    }
                },
            )
        }
        if (refreshError != null) {
            item {
                AppInlineError(
                    message = refreshError,
                    onRetry = onRefreshPlan,
                    modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x2),
                )
            }
        }
        item {
            ExamCard(modifier = Modifier.padding(horizontal = Space.x4)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("Прогресс плана", style = MaterialTheme.typography.titleMedium, color = colors.onSurface)
                        Spacer(Modifier.height(2.dp))
                        Text(
                            "${plan.completedItems} из ${plan.totalItems} пунктов · версия ${plan.version}",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                        )
                    }
                    Text(
                        text = "${plan.progressPercent}%",
                        style = MaterialTheme.typography.displaySmall,
                        color = colors.primary,
                        fontWeight = FontWeight.Bold,
                    )
                }
                Spacer(Modifier.height(10.dp))
                EtLinearProgress(progress = plan.progressPercent / 100f, color = colors.secondary, height = 8.dp)
                Spacer(Modifier.height(14.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                    PillTag(
                        text = "Цель: ${plan.targetScore}",
                        containerColor = colors.accentContainer,
                        contentColor = colors.onAccentContainer,
                        icon = Icons.Rounded.Flag,
                    )
                    PillTag(
                        text = "${plan.dailyMinutes} мин/день",
                        icon = Icons.Rounded.Schedule,
                    )
                    plan.examDate?.let { date ->
                        PillTag(text = DateText.formatDateShort(date), icon = Icons.Rounded.Flag)
                    }
                }
                if (plan.rationale.isNotBlank()) {
                    Spacer(Modifier.height(14.dp))
                    Surface(
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(14.dp),
                        color = colors.surfaceVariant,
                    ) {
                        Column(Modifier.padding(12.dp)) {
                            Text("Почему такой порядок", style = MaterialTheme.typography.labelLarge, color = colors.onSurface)
                            Spacer(Modifier.height(4.dp))
                            Text(plan.rationale, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                        }
                    }
                }
                Spacer(Modifier.height(14.dp))
                SecondaryButton(
                    text = if (refreshingPlan) "Обновляем план…" else "Обновить план",
                    onClick = onRefreshPlan,
                    loading = refreshingPlan,
                    enabled = !refreshingPlan,
                    icon = Icons.Rounded.Refresh,
                    modifier = Modifier.fillMaxWidth(),
                )
                if (plan.updatedAt != null) {
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = "Обновлён ${DateText.formatDateTime(plan.updatedAt)}",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                }
            }
        }
        item {
            Spacer(Modifier.height(Space.x6))
            SectionTitle(
                title = "Шаги плана",
                overline = "Двигайся по порядку",
                modifier = Modifier.padding(horizontal = Space.x4),
            )
            Spacer(Modifier.height(Space.x3))
        }
        items(plan.items, key = { it.id }) { item ->
            PlanItemCard(
                item = item,
                highlighted = item.id == nextId,
                onClick = { item.recommendedTaskId?.let(onOpenTask) },
                onStart = { item.recommendedTaskId?.let(onOpenTask) },
                modifier = Modifier.padding(horizontal = Space.x4, vertical = 6.dp),
            )
        }
        if (plan.items.isEmpty()) {
            item {
                EmptyState(
                    icon = Icons.Rounded.Map,
                    title = "В плане пока нет шагов",
                    body = "Обнови план — мы пересоберём его по актуальной карте знаний.",
                    primaryLabel = "Обновить план",
                    onPrimary = onRefreshPlan,
                    modifier = Modifier.padding(horizontal = Space.x4),
                )
            }
        }
        item {
            Spacer(Modifier.height(Space.x4))
            Text(
                text = "План пересчитывается после каждой попытки: освоенные темы закрываются, а ошибки возвращаются в работу. Если хочешь пересобрать маршрут вручную — нажми «Обновить план».",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
                modifier = Modifier.padding(horizontal = Space.x4),
            )
        }
    }
}

@Composable
private fun PlanItemCard(
    item: PlanItem,
    highlighted: Boolean,
    onClick: () -> Unit,
    onStart: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    val completed = item.status == PlanItemStatus.COMPLETED
    val inProgress = item.status == PlanItemStatus.IN_PROGRESS
    val container = when {
        completed -> colors.surfaceVariant.copy(alpha = 0.6f)
        highlighted -> colors.surface
        else -> colors.surface
    }
    val shape = RoundedCornerShape(20.dp)
    Surface(
        onClick = onClick,
        enabled = item.recommendedTaskId != null,
        modifier = modifier.fillMaxWidth(),
        shape = shape,
        color = container,
        border = BorderStroke(if (highlighted && !completed) 1.5.dp else 1.dp, if (highlighted && !completed) colors.primary.copy(alpha = 0.55f) else colors.outlineVariant),
    ) {
        Column(Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.Top) {
                Box(
                    modifier = Modifier
                        .size(32.dp)
                        .clip(CircleShape)
                        .background(
                            when {
                                completed -> colors.successContainer
                                inProgress || highlighted -> colors.primary
                                else -> colors.surfaceVariant
                            },
                        ),
                    contentAlignment = Alignment.Center,
                ) {
                    if (completed) {
                        Icon(Icons.Rounded.Check, contentDescription = "Готово", tint = colors.onSuccessContainer, modifier = Modifier.size(18.dp))
                    } else {
                        Text(
                            text = "${item.position}",
                            style = MaterialTheme.typography.labelLarge,
                            color = if (inProgress || highlighted) colors.onPrimary else colors.onSurfaceVariant,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        PillTag(
                            text = item.status.label,
                            icon = if (completed) Icons.Rounded.Check else null,
                            containerColor = when {
                                completed -> colors.successContainer
                                inProgress -> colors.primaryContainer
                                else -> colors.surfaceVariant
                            },
                            contentColor = when {
                                completed -> colors.onSuccessContainer
                                inProgress -> colors.onPrimaryContainer
                                else -> colors.onSurfaceVariant
                            },
                        )
                        if (item.priority == 1 && !completed) {
                            PillTag(
                                text = "Приоритет",
                                containerColor = colors.accentContainer,
                                contentColor = colors.onAccentContainer,
                            )
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = item.title,
                        style = MaterialTheme.typography.titleMedium,
                        color = if (completed) colors.onSurfaceVariant else colors.onSurface,
                    )
                    if (item.description.isNotBlank()) {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = item.description,
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurfaceVariant,
                        )
                    }
                    Spacer(Modifier.height(10.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = item.topic.title,
                            style = MaterialTheme.typography.labelMedium,
                            color = colors.muted,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f),
                        )
                        Spacer(Modifier.width(8.dp))
                        Icon(Icons.Rounded.Schedule, contentDescription = null, tint = colors.muted, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("${item.estimatedMinutes} мин", style = MaterialTheme.typography.labelMedium, color = colors.muted)
                    }
                    val masteryAtPlan = item.masteryAtPlan
                    if (masteryAtPlan != null && !completed) {
                        Spacer(Modifier.height(8.dp))
                        Text(
                            text = "Освоено ${(masteryAtPlan * 100).toInt()}% на старте",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                        )
                    }
                }
            }
            if (!completed) {
                Spacer(Modifier.height(14.dp))
                if (highlighted) {
                    PrimaryButton(
                        text = if (inProgress) "Продолжить" else "Начать",
                        icon = Icons.Rounded.PlayArrow,
                        onClick = onStart,
                        enabled = item.recommendedTaskId != null,
                        modifier = Modifier.fillMaxWidth(),
                    )
                } else {
                    SecondaryButton(
                        text = if (inProgress) "Продолжить" else "Начать",
                        icon = Icons.Rounded.PlayArrow,
                        onClick = onStart,
                        enabled = item.recommendedTaskId != null,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                if (item.recommendedTaskId == null) {
                    Spacer(Modifier.height(6.dp))
                    Text(
                        "Задание для этого шага ещё подбирается. Попробуй обновить план.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                }
            } else {
                Spacer(Modifier.height(8.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Check, contentDescription = null, tint = colors.success, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = "Пункт закрыт — тема освоена",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                }
            }
        }
    }
}
