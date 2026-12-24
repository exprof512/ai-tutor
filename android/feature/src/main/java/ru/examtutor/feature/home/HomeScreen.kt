package ru.examtutor.feature.home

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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Insights
import androidx.compose.material.icons.rounded.LocalFireDepartment
import androidx.compose.material.icons.rounded.MenuBook
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.RadioButtonUnchecked
import androidx.compose.material.icons.rounded.School
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.TrendingUp
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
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
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamMark
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.ProgressRing
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SectionTitle
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ExamReadiness
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.PlanItemStatus
import ru.examtutor.domain.model.ProgressSnapshot
import ru.examtutor.domain.model.ReadinessStatus
import ru.examtutor.domain.model.StudyPlan
import ru.examtutor.domain.model.TutorSessionSummary
import ru.examtutor.domain.model.TutorStatus
import ru.examtutor.domain.model.User
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.domain.repository.DiagnosticRepository
import ru.examtutor.domain.repository.PlanRepository
import ru.examtutor.domain.repository.ProgressRepository
import ru.examtutor.domain.repository.TutorRepository
import ru.examtutor.domain.util.AnswerUtils
import ru.examtutor.domain.util.DateText
import ru.examtutor.core.markdown.LatexPlain
import ru.examtutor.domain.util.ReadinessText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.MainScaffold
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.family.PendingFamilyBanner
import ru.examtutor.feature.navigation.MainTab
import java.time.LocalDate
import java.time.temporal.ChronoUnit
import javax.inject.Inject

data class HomeState(
    val loading: Boolean = true,
    val refreshing: Boolean = false,
    val user: User? = null,
    val progress: ProgressSnapshot? = null,
    val plan: StudyPlan? = null,
    val planError: String? = null,
    val activeTutor: TutorSessionSummary? = null,
    val activeDiagnosticId: String? = null,
    val error: AppError? = null,
    val refreshError: String? = null,
    val profileMissing: Boolean = false,
    val loaded: Boolean = false,
)

@HiltViewModel
class HomeViewModel @Inject constructor(
    private val authRepository: AuthRepository,
    private val progressRepository: ProgressRepository,
    private val planRepository: PlanRepository,
    private val tutorRepository: TutorRepository,
    private val diagnosticRepository: DiagnosticRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(HomeState())
    val state: StateFlow<HomeState> = _state.asStateFlow()
    private var lastLoadAt = 0L

    init { load() }

    fun retry() = load()

    /** Called on every ON_RESUME; debounced so the first composition doesn't double-fetch. */
    fun refresh() {
        val now = android.os.SystemClock.elapsedRealtime()
        if (_state.value.loading || _state.value.refreshing) return
        if (now - lastLoadAt < 1200) return
        load(silent = true)
    }

    fun load(silent: Boolean = false) {
        if (_state.value.loading && silent) return
        lastLoadAt = android.os.SystemClock.elapsedRealtime()
        viewModelScope.launch {
            _state.update {
                if (silent || it.loaded) it.copy(refreshing = true, refreshError = null)
                else it.copy(loading = true, error = null)
            }
            val me = authRepository.me()
            if (me is AppResult.Failure) {
                _state.update {
                    if (silent || it.loaded) it.copy(refreshing = false, refreshError = me.error.userMessage)
                    else it.copy(loading = false, error = me.error)
                }
                return@launch
            }
            val user = (me as AppResult.Success).data
            val profile = user.profile
            val activeDiagnostic = runCatching { diagnosticRepository.activeSessionId() }.getOrNull()
            if (profile == null) {
                _state.update {
                    it.copy(loading = false, refreshing = false, user = user, profileMissing = true, loaded = true)
                }
                return@launch
            }
            val results = coroutineScope {
                val p = async { progressRepository.progress(30) }
                val plan = async { planRepository.getPlan() }
                val tutors = async { runCatching { tutorRepository.sessions(limit = 10) }.getOrNull() }
                Triple(p.await(), plan.await(), tutors.await())
            }
            val (progressResult, planResult, tutorsResult) = results
            val activeTutor = (tutorsResult as? AppResult.Success)?.data?.firstOrNull { it.status == TutorStatus.ACTIVE }
            when (progressResult) {
                is AppResult.Success -> {
                    val plan = (planResult as? AppResult.Success)?.data
                    val planError = (planResult as? AppResult.Failure)?.error?.userMessage
                    _state.update {
                        it.copy(
                            loading = false,
                            refreshing = false,
                            user = user,
                            progress = progressResult.data,
                            plan = plan,
                            planError = planError,
                            activeTutor = activeTutor,
                            activeDiagnosticId = activeDiagnostic,
                            error = null,
                            refreshError = null,
                            profileMissing = false,
                            loaded = true,
                        )
                    }
                }
                is AppResult.Failure -> {
                    _state.update {
                        if (it.loaded) it.copy(refreshing = false, refreshError = progressResult.error.userMessage)
                        else it.copy(loading = false, error = progressResult.error, user = user, loaded = true)
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeScreen(
    onTab: (MainTab) -> Unit,
    onOpenTask: (String) -> Unit,
    onOpenTutor: (String) -> Unit,
    onOpenDiagnostic: (String?) -> Unit,
    onOpenPlan: () -> Unit,
    onOpenExamSetup: () -> Unit,
    onOpenProfile: () -> Unit = { onTab(MainTab.PROFILE) },
) {
    val vm: HomeViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors

    LaunchedEffect(state.profileMissing) { if (state.profileMissing) onOpenExamSetup() }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }

    MainScaffold(current = MainTab.HOME, onSelect = onTab) { padding ->
        Box(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
            when {
                state.loading && !state.loaded -> HomeSkeleton()
                state.error != null && state.progress == null -> Column(
                    modifier = Modifier.fillMaxSize().padding(horizontal = Space.x4),
                ) {
                    Spacer(Modifier.height(80.dp))
                    AppErrorView(
                        error = state.error!!,
                        onRetry = vm::retry,
                        title = "Не удалось загрузить главную",
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                state.user != null && state.progress != null -> PullToRefreshBox(
                    isRefreshing = state.refreshing,
                    onRefresh = vm::refresh,
                    modifier = Modifier.fillMaxSize(),
                ) {
                    HomeContent(
                        state = state,
                        onRefresh = vm::refresh,
                        onTab = onTab,
                        onOpenTask = onOpenTask,
                        onOpenTutor = onOpenTutor,
                        onOpenDiagnostic = onOpenDiagnostic,
                        onOpenPlan = onOpenPlan,
                        onOpenProfile = onOpenProfile,
                    )
                }
                else -> HomeSkeleton()
            }
        }
    }
}

@Composable
private fun HomeSkeleton() {
    Column(Modifier.fillMaxSize().padding(top = 24.dp)) {
        SkeletonCardList(count = 3, showHeader = true)
    }
}

@Composable
private fun HomeContent(
    state: HomeState,
    onRefresh: () -> Unit,
    onTab: (MainTab) -> Unit,
    onOpenTask: (String) -> Unit,
    onOpenTutor: (String) -> Unit,
    onOpenDiagnostic: (String?) -> Unit,
    onOpenPlan: () -> Unit,
    onOpenProfile: () -> Unit,
) {
    val colors = ExamTheme.colors
    val user = state.user ?: return
    val profile = user.profile ?: return
    val progress = state.progress ?: return
    val firstDate = profile.examDate
    val today = LocalDate.now()
    val daysLeft = firstDate?.let { ChronoUnit.DAYS.between(today, it) }
    val name = user.displayName.trim().substringBefore(' ').ifBlank { "друг" }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(bottom = Space.x6),
    ) {
        item {
            ScreenHeader(
                title = "Привет, $name!",
                subtitle = if (profile.diagnosticCompleted) {
                    "Продолжаем готовиться к ${profile.examType.label}. Один шаг сегодня — уже движение."
                } else {
                    "Давай поймём, с чего начать подготовку к ${profile.examType.label}."
                },
                trailing = {
                    Box(
                        modifier = Modifier
                            .size(44.dp)
                            .clip(CircleShape)
                            .background(colors.primaryContainer)
                            .clickable(onClickLabel = "Открыть профиль") { onTab(MainTab.PROFILE) },
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            text = name.take(1).uppercase(),
                            style = MaterialTheme.typography.titleMedium,
                            color = colors.onPrimaryContainer,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                },
            )
        }

        if (state.refreshError != null) {
            item {
                AppInlineError(
                    message = state.refreshError,
                    modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x2),
                    onRetry = onRefresh,
                )
            }
        }

        item(key = "family-pending-banner") {
            PendingFamilyBanner(
                onOpenProfile = onOpenProfile,
                modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x2),
            )
        }
        if (state.planError != null) {
            item {
                AppInlineError(
                    message = "План не загрузился: ${state.planError}",
                    tone = NoticeTone.WARNING,
                    modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x2),
                    onRetry = onOpenPlan,
                    retryLabel = "Открыть план",
                )
            }
        }

        if (!profile.diagnosticCompleted) {
            item {
                DiagnosticBanner(
                    hasActiveSession = state.activeDiagnosticId != null,
                    onClick = { onOpenDiagnostic(state.activeDiagnosticId) },
                    modifier = Modifier.padding(horizontal = Space.x4, vertical = Space.x2),
                )
            }
        }

        item {
            Spacer(Modifier.height(Space.x3))
            HeroCard(
                examType = profile.examType,
                targetScore = profile.targetScore,
                examDate = firstDate,
                daysLeft = daysLeft,
                plan = state.plan,
                modifier = Modifier.padding(horizontal = Space.x4),
            )
        }

        item {
            Spacer(Modifier.height(Space.x4))
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
                horizontalArrangement = Arrangement.spacedBy(Space.x3),
            ) {
                MiniStat(
                    icon = Icons.Rounded.LocalFireDepartment,
                    label = "Серия",
                    value = "${progress.summary.streakDays}",
                    unit = ReadinessText.plural(progress.summary.streakDays, "день", "дня", "дней"),
                    accent = if (progress.summary.streakDays > 0) colors.accent else colors.muted,
                    modifier = Modifier.weight(1f),
                )
                MiniStat(
                    icon = Icons.Rounded.TaskAlt,
                    label = "Решено",
                    value = "${progress.summary.tasksSolved}",
                    unit = "заданий",
                    accent = colors.secondary,
                    modifier = Modifier.weight(1f),
                )
                MiniStat(
                    icon = Icons.Rounded.Insights,
                    label = "Точность",
                    value = if (progress.summary.attemptsCount > 0) AnswerUtils.formatPercent(progress.summary.accuracyPercent) else "—",
                    unit = null,
                    accent = colors.primary,
                    modifier = Modifier.weight(1f),
                )
            }
        }

        if (state.activeTutor != null) {
            item {
                Spacer(Modifier.height(Space.x5))
                ContinueTutorCard(
                    session = state.activeTutor,
                    onClick = { onOpenTutor(state.activeTutor.id) },
                    modifier = Modifier.padding(horizontal = Space.x4),
                )
            }
        }

        item {
            Spacer(Modifier.height(Space.x6))
            SectionTitle(
                title = "Продолжить подготовку",
                overline = "Твой следующий шаг",
                modifier = Modifier.padding(horizontal = Space.x4),
                trailing = {
                    EtTextButton(text = "Весь план", onClick = onOpenPlan)
                },
            )
            Spacer(Modifier.height(Space.x3))
            NextStepCard(
                plan = state.plan,
                diagnosticCompleted = profile.diagnosticCompleted,
                onOpenTask = onOpenTask,
                onOpenDiagnostic = { onOpenDiagnostic(state.activeDiagnosticId) },
                onOpenPlan = onOpenPlan,
                modifier = Modifier.padding(horizontal = Space.x4),
            )
        }

        item {
            Spacer(Modifier.height(Space.x6))
            SectionTitle(
                title = "Быстрые действия",
                modifier = Modifier.padding(horizontal = Space.x4),
            )
            Spacer(Modifier.height(Space.x3))
            Column(
                modifier = Modifier.padding(horizontal = Space.x4),
                verticalArrangement = Arrangement.spacedBy(Space.x3),
            ) {
                Row(horizontalArrangement = Arrangement.spacedBy(Space.x3)) {
                    QuickAction(
                        icon = Icons.Rounded.AutoAwesome,
                        title = if (profile.diagnosticCompleted) "Диагностика" else "Пройти диагностику",
                        subtitle = if (profile.diagnosticCompleted) "Проверить себя снова" else "до 10 вопросов · 15 минут",
                        container = colors.primaryContainer,
                        tint = colors.onPrimaryContainer,
                        onClick = { onOpenDiagnostic(state.activeDiagnosticId) },
                        modifier = Modifier.weight(1f),
                    )
                    QuickAction(
                        icon = Icons.Rounded.MenuBook,
                        title = "Каталог заданий",
                        subtitle = "Проверенные задачи",
                        container = colors.secondaryContainer,
                        tint = colors.onSecondaryContainer,
                        onClick = { onTab(MainTab.CATALOG) },
                        modifier = Modifier.weight(1f),
                    )
                }
                Row(horizontalArrangement = Arrangement.spacedBy(Space.x3)) {
                    QuickAction(
                        icon = Icons.Rounded.School,
                        title = "ИИ-тьютор",
                        subtitle = "Разобрать задание",
                        container = colors.accentContainer,
                        tint = colors.onAccentContainer,
                        onClick = { onTab(MainTab.CATALOG) },
                        modifier = Modifier.weight(1f),
                    )
                    QuickAction(
                        icon = Icons.Rounded.TrendingUp,
                        title = "Слабые темы",
                        subtitle = if (progress.weakTopics.isEmpty()) "Пока нет данных" else "${progress.weakTopics.size} ${ReadinessText.plural(progress.weakTopics.size, "тема", "темы", "тем")}",
                        container = colors.surfaceVariant,
                        tint = colors.onSurfaceVariant,
                        onClick = { onTab(MainTab.PROGRESS) },
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        }

        item {
            Spacer(Modifier.height(Space.x6))
            ReadinessCard(
                readiness = progress.examReadiness,
                onOpenProgress = { onTab(MainTab.PROGRESS) },
                modifier = Modifier.padding(horizontal = Space.x4),
            )
            Spacer(Modifier.height(Space.x5))
            Text(
                text = "ЭкзамТьютор — персональный ИИ-репетитор по математике для подготовки к ОГЭ и ЕГЭ. Он не заменяет учителя и не гарантирует балл на экзамене. Ответы тьютора могут содержать ошибки — проверяй разбор.",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
                modifier = Modifier.padding(horizontal = Space.x4),
            )
        }
    }
}

@Composable
private fun DiagnosticBanner(hasActiveSession: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val colors = ExamTheme.colors
    Surface(
        onClick = onClick,
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = colors.primaryContainer,
        contentColor = colors.onPrimaryContainer,
    ) {
        Row(
            modifier = Modifier.padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(44.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(colors.primary),
                contentAlignment = Alignment.Center,
            ) {
                Icon(Icons.Rounded.AutoAwesome, contentDescription = null, tint = colors.onPrimary, modifier = Modifier.size(22.dp))
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    text = if (hasActiveSession) "Диагностика уже идёт" else "Начни с диагностики",
                    style = MaterialTheme.typography.titleSmall,
                    color = colors.onPrimaryContainer,
                )
                Spacer(Modifier.height(2.dp))
                Text(
                    text = if (hasActiveSession) {
                        "Таймер продолжает идти. Вернись и заверши диагностику."
                    } else {
                        "До 10 вопросов за 15 минут. Покажем сильные темы и соберём личный план."
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onPrimaryContainer.copy(alpha = 0.85f),
                )
            }
            Spacer(Modifier.width(8.dp))
            PillTag(
                text = if (hasActiveSession) "Продолжить" else "Начать",
                containerColor = colors.onPrimary.copy(alpha = 0.14f),
                contentColor = colors.onPrimaryContainer,
            )
        }
    }
}

@Composable
private fun HeroCard(
    examType: ExamType,
    targetScore: Int,
    examDate: LocalDate?,
    daysLeft: Long?,
    plan: StudyPlan?,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    val shape = RoundedCornerShape(24.dp)
    Box(
        modifier = modifier
            .fillMaxWidth()
            .clip(shape)
            .background(Brush.linearGradient(listOf(colors.heroStart, colors.heroEnd))),
    ) {
        Column(Modifier.padding(20.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                PillTag(
                    text = if (examType == ExamType.OGE) "ОГЭ · Математика" else "ЕГЭ · Профиль",
                    containerColor = Color.White.copy(alpha = 0.16f),
                    contentColor = colors.heroOn,
                )
                Spacer(Modifier.weight(1f))
                ExamMark(
                    size = 38.dp,
                    containerColor = Color.White.copy(alpha = 0.16f),
                    lineColor = colors.heroOn,
                    sparkColor = colors.heroSpark,
                )
            }
            Spacer(Modifier.height(18.dp))
            if (examDate != null && daysLeft != null) {
                when {
                    daysLeft > 0 -> {
                        Row(verticalAlignment = Alignment.Bottom) {
                            Text(
                                text = "$daysLeft",
                                style = MaterialTheme.typography.displayLarge.copy(fontWeight = FontWeight.Bold),
                                color = colors.heroOn,
                            )
                            Spacer(Modifier.width(8.dp))
                            Text(
                                text = if (daysLeft == 1L) "день\nдо экзамена" else "дней\nдо экзамена",
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.heroOnMuted,
                                modifier = Modifier.padding(bottom = 4.dp),
                            )
                        }
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "${DateText.formatDateRu(examDate)} · ${examType.label}",
                            style = MaterialTheme.typography.labelMedium,
                            color = colors.heroOnMuted,
                        )
                    }
                    daysLeft == 0L -> {
                        Text("Экзамен сегодня", style = MaterialTheme.typography.headlineSmall, color = colors.heroOn)
                        Spacer(Modifier.height(4.dp))
                        Text("Спокойно. Ты уже сделал главное — подготовился.", style = MaterialTheme.typography.bodyMedium, color = colors.heroOnMuted)
                    }
                    else -> {
                        Text("Экзамен уже прошёл", style = MaterialTheme.typography.headlineSmall, color = colors.heroOn)
                        Spacer(Modifier.height(4.dp))
                        Text("Обнови дату в профиле, если готовишься к следующему.", style = MaterialTheme.typography.bodyMedium, color = colors.heroOnMuted)
                    }
                }
            } else {
                Text(
                    text = "Готовимся без дедлайна",
                    style = MaterialTheme.typography.headlineSmall,
                    color = colors.heroOn,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "Дату экзамена можно добавить в профиле — тогда покажем, сколько дней осталось.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.heroOnMuted,
                )
            }
            Spacer(Modifier.height(18.dp))
            Box(Modifier.fillMaxWidth().height(1.dp).background(Color.White.copy(alpha = 0.16f)))
            Spacer(Modifier.height(14.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Цель", style = MaterialTheme.typography.labelSmall, color = colors.heroOnMuted)
                    Spacer(Modifier.height(2.dp))
                    Text(
                        text = "$targetScore ${if (examType == ExamType.OGE) "балл" else "баллов"}",
                        style = MaterialTheme.typography.titleMedium,
                        color = colors.heroOn,
                    )
                }
                if (plan != null) {
                    Column(horizontalAlignment = Alignment.End) {
                        Text("План", style = MaterialTheme.typography.labelSmall, color = colors.heroOnMuted)
                        Spacer(Modifier.height(2.dp))
                        Text(
                            text = "${plan.progressPercent}% · ${plan.completedItems} из ${plan.totalItems}",
                            style = MaterialTheme.typography.titleSmall,
                            color = colors.heroOn,
                        )
                    }
                } else {
                    Text(
                        text = "План — после диагностики",
                        style = MaterialTheme.typography.labelMedium,
                        color = colors.heroOnMuted,
                    )
                }
            }
            if (plan != null) {
                Spacer(Modifier.height(10.dp))
                EtLinearProgress(
                    progress = plan.progressPercent / 100f,
                    color = colors.heroSpark,
                    trackColor = Color.White.copy(alpha = 0.18f),
                    height = 6.dp,
                )
            }
        }
    }
}

@Composable
private fun MiniStat(
    icon: ImageVector,
    label: String,
    value: String,
    unit: String?,
    accent: Color,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(18.dp),
        color = colors.surface,
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(Modifier.padding(horizontal = 12.dp, vertical = 12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(icon, contentDescription = null, tint = accent, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(5.dp))
                Text(
                    text = label,
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Spacer(Modifier.height(6.dp))
            Row(verticalAlignment = Alignment.Bottom) {
                Text(
                    text = value,
                    style = MaterialTheme.typography.titleLarge.copy(fontWeight = FontWeight.Bold),
                    color = colors.onSurface,
                    maxLines = 1,
                )
                if (unit != null) {
                    Spacer(Modifier.width(3.dp))
                    Text(
                        text = unit,
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                        modifier = Modifier.padding(bottom = 2.dp),
                    )
                }
            }
        }
    }
}

@Composable
private fun ContinueTutorCard(
    session: TutorSessionSummary,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    ExamCard(onClick = onClick, modifier = modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                modifier = Modifier
                    .size(40.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(colors.secondaryContainer),
                contentAlignment = Alignment.Center,
            ) {
                Icon(Icons.Rounded.School, contentDescription = null, tint = colors.onSecondaryContainer, modifier = Modifier.size(20.dp))
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    text = "ПРОДОЛЖИТЬ ЗАНЯТИЕ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(2.dp))
                Text(
                    text = session.topicTitle.ifBlank { "Диалог с тьютором" },
                    style = MaterialTheme.typography.titleSmall,
                    color = colors.onSurface,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Icon(Icons.Rounded.ChevronRight, contentDescription = "Открыть диалог", tint = colors.muted, modifier = Modifier.size(22.dp))
        }
        Spacer(Modifier.height(10.dp))
        Text(
            text = LatexPlain.toPlain(session.taskStatementPreview).take(140),
            style = MaterialTheme.typography.bodyMedium,
            color = colors.onSurfaceVariant,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
        Spacer(Modifier.height(12.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            PillTag(
                text = session.mode.label,
                containerColor = colors.secondaryContainer,
                contentColor = colors.onSecondaryContainer,
            )
            Spacer(Modifier.width(8.dp))
            Text("Прогресс ${session.progress}%", style = MaterialTheme.typography.labelMedium, color = colors.muted)
            Spacer(Modifier.weight(1f))
            Text("Открыть", style = MaterialTheme.typography.labelLarge, color = colors.primary)
        }
        Spacer(Modifier.height(8.dp))
        EtLinearProgress(progress = session.progress / 100f, color = colors.secondary, height = 5.dp)
    }
}

@Composable
private fun NextStepCard(
    plan: StudyPlan?,
    diagnosticCompleted: Boolean,
    onOpenTask: (String) -> Unit,
    onOpenDiagnostic: () -> Unit,
    onOpenPlan: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    if (plan == null) {
        ExamCard(modifier = modifier.fillMaxWidth(), containerColor = colors.surface) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier
                        .size(44.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .background(colors.accentContainer),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.AutoAwesome, contentDescription = null, tint = colors.onAccentContainer, modifier = Modifier.size(22.dp))
                }
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        text = if (diagnosticCompleted) "План обновляется" else "План появится после диагностики",
                        style = MaterialTheme.typography.titleSmall,
                        color = colors.onSurface,
                    )
                    Spacer(Modifier.height(2.dp))
                    Text(
                        text = if (diagnosticCompleted) {
                            "Он появится здесь, как только сервер его соберёт. Загляни в раздел «План»."
                        } else {
                            "Она занимает около 15 минут и помогает выбрать, с чего начать."
                        },
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                }
            }
            Spacer(Modifier.height(14.dp))
            if (diagnosticCompleted) {
                PrimaryButton(text = "Открыть план", onClick = onOpenPlan, modifier = Modifier.fillMaxWidth())
            } else {
                PrimaryButton(text = "Пройти диагностику", onClick = onOpenDiagnostic, modifier = Modifier.fillMaxWidth())
            }
        }
        return
    }
    val next = plan.nextItem
    ExamCard(modifier = modifier.fillMaxWidth()) {
        if (next == null) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Check, contentDescription = null, tint = colors.success, modifier = Modifier.size(22.dp))
                Spacer(Modifier.width(8.dp))
                Text("Все пункты плана выполнены", style = MaterialTheme.typography.titleMedium, color = colors.onSurface)
            }
            Spacer(Modifier.height(6.dp))
            Text(
                "Отличная работа. Можно повторить диагностику или взять новое задание в каталоге.",
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
            Spacer(Modifier.height(12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                PrimaryButton(text = "Открыть план", onClick = onOpenPlan, modifier = Modifier.weight(1f))
                SecondaryButton(text = "Каталог", onClick = onOpenPlan, modifier = Modifier.weight(1f))
            }
        } else {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier
                        .size(34.dp)
                        .clip(CircleShape)
                        .background(colors.accentContainer),
                    contentAlignment = Alignment.Center,
                ) {
                    Text("${next.priority}", style = MaterialTheme.typography.titleSmall, color = colors.onAccentContainer, fontWeight = FontWeight.Bold)
                }
                Spacer(Modifier.width(10.dp))
                PillTag(
                    text = if (next.status == PlanItemStatus.IN_PROGRESS) "В работе" else "Следующий шаг",
                    containerColor = if (next.status == PlanItemStatus.IN_PROGRESS) colors.primaryContainer else colors.accentContainer,
                    contentColor = if (next.status == PlanItemStatus.IN_PROGRESS) colors.onPrimaryContainer else colors.onAccentContainer,
                )
                Spacer(Modifier.weight(1f))
                Text("${next.estimatedMinutes} мин", style = MaterialTheme.typography.labelMedium, color = colors.muted)
            }
            Spacer(Modifier.height(10.dp))
            Text(next.title, style = MaterialTheme.typography.titleMedium, color = colors.onSurface)
            if (next.description.isNotBlank()) {
                Spacer(Modifier.height(4.dp))
                Text(next.description, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis)
            }
            Spacer(Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(next.topic.title, style = MaterialTheme.typography.labelMedium, color = colors.muted, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text("${plan.completedItems} из ${plan.totalItems} пунктов", style = MaterialTheme.typography.labelMedium, color = colors.muted)
            }
            Spacer(Modifier.height(8.dp))
            EtLinearProgress(progress = plan.progressPercent / 100f, color = colors.secondary, height = 5.dp)
            Spacer(Modifier.height(14.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                PrimaryButton(
                    text = "Продолжить",
                    icon = Icons.Rounded.PlayArrow,
                    onClick = { next.recommendedTaskId?.let(onOpenTask) ?: onOpenPlan() },
                    modifier = Modifier.weight(1f),
                )
                SecondaryButton(
                    text = "План",
                    onClick = onOpenPlan,
                )
            }
        }
    }
}

@Composable
private fun QuickAction(
    icon: ImageVector,
    title: String,
    subtitle: String,
    container: Color,
    tint: Color,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    Surface(
        onClick = onClick,
        modifier = modifier.heightIn(min = 104.dp),
        shape = RoundedCornerShape(20.dp),
        color = colors.surface,
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(Modifier.padding(14.dp)) {
            Box(
                modifier = Modifier
                    .size(38.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(container),
                contentAlignment = Alignment.Center,
            ) {
                Icon(icon, contentDescription = null, tint = tint, modifier = Modifier.size(20.dp))
            }
            Spacer(Modifier.height(10.dp))
            Text(title, style = MaterialTheme.typography.titleSmall, color = colors.onSurface, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(2.dp))
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = colors.muted, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
}

/** Readiness block reused on Home and Progress. */
@Composable
fun ReadinessCard(
    readiness: ExamReadiness,
    onOpenProgress: (() -> Unit)?,
    modifier: Modifier = Modifier,
    showBasisWhenAvailable: Boolean = true,
) {
    val colors = ExamTheme.colors
    val available = ReadinessText.isAvailable(readiness)
    val levelColor = when (readiness.level) {
        "high" -> colors.success
        "low" -> colors.accent
        else -> colors.primary
    }
    val levelContainer = when (readiness.level) {
        "high" -> colors.successContainer
        "low" -> colors.accentContainer
        else -> colors.primaryContainer
    }
    val levelContent = when (readiness.level) {
        "high" -> colors.onSuccessContainer
        "low" -> colors.onAccentContainer
        else -> colors.onPrimaryContainer
    }
    ExamCard(modifier = modifier.fillMaxWidth(), containerColor = colors.surface) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = "Готовность к экзамену",
                style = MaterialTheme.typography.titleMedium,
                color = colors.onSurface,
                modifier = Modifier.weight(1f),
            )
            PillTag(
                text = if (available) "по текущим данным" else "мало данных",
                containerColor = colors.surfaceVariant,
                contentColor = colors.onSurfaceVariant,
            )
        }
        Spacer(Modifier.height(14.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            ProgressRing(
                progress = if (available) (readiness.percent ?: 0) / 100f else null,
                size = 118.dp,
                strokeWidth = 10.dp,
                color = levelColor,
                contentDescription = if (available) "Готовность ${readiness.percent}%, ${ReadinessText.levelLabel(readiness.level).lowercase()}" else ReadinessText.INSUFFICIENT_TITLE,
            ) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    if (available) {
                        Text(
                            text = "${readiness.percent}%",
                            style = MaterialTheme.typography.headlineMedium,
                            color = colors.onSurface,
                            fontWeight = FontWeight.Bold,
                        )
                        Text("готовность", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                    } else {
                        Icon(Icons.Rounded.AutoAwesome, contentDescription = null, tint = colors.muted, modifier = Modifier.size(26.dp))
                        Spacer(Modifier.height(4.dp))
                        Text("нет оценки", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                    }
                }
            }
            Spacer(Modifier.width(16.dp))
            Column(Modifier.weight(1f)) {
                if (available) {
                    PillTag(
                        text = ReadinessText.levelLabel(readiness.level),
                        containerColor = levelContainer,
                        contentColor = levelContent,
                    )
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = ReadinessText.levelDescription(readiness.level),
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                } else {
                    Text(
                        text = ReadinessText.INSUFFICIENT_TITLE,
                        style = MaterialTheme.typography.titleSmall,
                        color = colors.onSurface,
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = if (readiness.basis.isNotBlank()) readiness.basis else ReadinessText.basis(readiness),
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                }
            }
        }
        if (!available) {
            Spacer(Modifier.height(14.dp))
            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(14.dp),
                color = colors.surfaceVariant,
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    ChecklistRow(
                        text = if (readiness.diagnosticCompleted) "Диагностика пройдена" else "Пройти диагностику",
                        done = readiness.diagnosticCompleted,
                    )
                    ChecklistRow(
                        text = "Попытки: ${readiness.dataPoints} из ${readiness.minDataPoints}",
                        done = readiness.dataPoints >= readiness.minDataPoints,
                    )
                    ChecklistRow(
                        text = "Темы: ${readiness.topicsCovered} из ${readiness.minTopics}",
                        done = readiness.topicsCovered >= readiness.minTopics,
                    )
                }
            }
            Spacer(Modifier.height(10.dp))
            Text(
                text = "Готовность — ориентир по текущим результатам, а не прогноз балла на экзамене.",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        } else {
            if (showBasisWhenAvailable && readiness.basis.isNotBlank()) {
                Spacer(Modifier.height(12.dp))
                Text(
                    text = readiness.basis,
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                )
            }
            Spacer(Modifier.height(8.dp))
            Text(
                text = readiness.disclaimer.ifBlank { ReadinessText.disclaimer(readiness) },
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
        if (onOpenProgress != null) {
            Spacer(Modifier.height(8.dp))
            EtTextButton(text = "Подробнее в прогрессе", onClick = onOpenProgress, modifier = Modifier.align(Alignment.End))
        }
    }
}

@Composable
private fun ChecklistRow(text: String, done: Boolean) {
    val colors = ExamTheme.colors
    Row(verticalAlignment = Alignment.CenterVertically) {
        if (done) {
            Icon(Icons.Rounded.Check, contentDescription = "Выполнено", tint = colors.success, modifier = Modifier.size(18.dp))
        } else {
            Icon(Icons.Rounded.RadioButtonUnchecked, contentDescription = "Ещё не выполнено", tint = colors.muted, modifier = Modifier.size(18.dp))
        }
        Spacer(Modifier.width(8.dp))
        Text(
            text = text,
            style = MaterialTheme.typography.bodyMedium,
            color = if (done) colors.onSurfaceVariant else colors.onSurface,
        )
    }
}

// Kept for future loading states with a spinner.
@Composable
private fun TinySpinner() {
    CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp, color = ExamTheme.colors.primary)
}
