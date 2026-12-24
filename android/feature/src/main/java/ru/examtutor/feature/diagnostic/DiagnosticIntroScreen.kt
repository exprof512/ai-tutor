package ru.examtutor.feature.diagnostic

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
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
import ru.examtutor.core.design.EtDialog
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamMark
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.DiagnosticStatus
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.Profile
import ru.examtutor.domain.model.QuotaInfo
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.domain.repository.DiagnosticRepository
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.QuotaInfoBanner
import ru.examtutor.feature.components.FullScreenLoading
import javax.inject.Inject

data class DiagnosticIntroState(
    val loading: Boolean = true,
    val starting: Boolean = false,
    val profile: Profile? = null,
    val activeSessionId: String? = null,
    val completedSessionId: String? = null,
    val loadError: AppError? = null,
    val startError: String? = null,
    val startQuota: QuotaInfo? = null,
    val startedSessionId: String? = null,
    val needProfile: Boolean = false,
)

@HiltViewModel
class DiagnosticIntroViewModel @Inject constructor(
    private val authRepository: AuthRepository,
    private val diagnosticRepository: DiagnosticRepository,
    private val resultCache: DiagnosticResultCache,
) : ViewModel() {

    private val _state = MutableStateFlow(DiagnosticIntroState())
    val state: StateFlow<DiagnosticIntroState> = _state.asStateFlow()
    private var lastLoadAt = 0L

    init { load() }

    fun refresh() {
        val now = android.os.SystemClock.elapsedRealtime()
        if (_state.value.loading || _state.value.starting || now - lastLoadAt < 1200) return
        if (_state.value.startedSessionId != null || _state.value.completedSessionId != null) return
        load()
    }

    fun load() {
        lastLoadAt = android.os.SystemClock.elapsedRealtime()
        _state.update { it.copy(loading = true, loadError = null, startError = null) }
        viewModelScope.launch {
            val me = authRepository.me()
            if (me is AppResult.Failure) {
                _state.update { it.copy(loading = false, loadError = me.error) }
                return@launch
            }
            val profile = (me as AppResult.Success).data.profile
            if (profile == null) {
                _state.update { it.copy(loading = false, needProfile = true) }
                return@launch
            }
            val active = runCatching { diagnosticRepository.activeSessionId() }.getOrNull()
            if (active == null) {
                _state.update { it.copy(loading = false, profile = profile, activeSessionId = null, loadError = null) }
                return@launch
            }
            when (val check = diagnosticRepository.get(active)) {
                is AppResult.Success -> {
                    val session = check.data
                    when (session.status) {
                        DiagnosticStatus.COMPLETED -> {
                            session.result?.let { resultCache.put(it) }
                            runCatching { diagnosticRepository.setActiveSessionId(null) }
                            _state.update {
                                it.copy(
                                    loading = false,
                                    profile = profile,
                                    activeSessionId = null,
                                    completedSessionId = active,
                                    loadError = null,
                                )
                            }
                        }
                        DiagnosticStatus.IN_PROGRESS -> _state.update {
                            it.copy(loading = false, profile = profile, activeSessionId = active, loadError = null)
                        }
                        else -> {
                            runCatching { diagnosticRepository.setActiveSessionId(null) }
                            _state.update { it.copy(loading = false, profile = profile, activeSessionId = null, loadError = null) }
                        }
                    }
                }
                is AppResult.Failure -> {
                    val error = check.error
                    val notFound = error is AppError.Api && (
                        error.code in setOf("not_found", "diagnostic_not_found", "forbidden") || error.httpStatus == 404 ||
                            error.httpStatus == 403 || error.httpStatus == 422
                        )
                    if (notFound) {
                        runCatching { diagnosticRepository.setActiveSessionId(null) }
                        _state.update { it.copy(loading = false, profile = profile, activeSessionId = null, loadError = null) }
                    } else {
                        // Network problem: keep the id, the session screen will resync the timer.
                        _state.update { it.copy(loading = false, profile = profile, activeSessionId = active, loadError = null) }
                    }
                }
            }
        }
    }

    fun start(forceNew: Boolean = false) {
        val current = _state.value
        if (current.starting) return
        val profile = current.profile
        if (profile == null) {
            _state.update { it.copy(needProfile = true) }
            return
        }
        if (!forceNew && current.activeSessionId != null) return
        _state.update { it.copy(starting = true, startError = null, startQuota = null) }
        viewModelScope.launch {
            when (val result = diagnosticRepository.start(profile.examType, profile.subjectCode)) {
                is AppResult.Success -> {
                    _state.update {
                        it.copy(
                            starting = false,
                            startedSessionId = result.data.id,
                            activeSessionId = null,
                            startError = null,
                        )
                    }
                }
                is AppResult.Failure -> {
                    val error = result.error
                    val profileRequired = error is AppError.Api && error.code == "profile_required"
                    val quota = (error as? AppError.Api)?.quota?.takeIf {
                        error.code == "quota_exceeded" || error.code == "cost_limit_reached" || it.upgradeRequired
                    }
                    _state.update {
                        it.copy(
                            starting = false,
                            needProfile = profileRequired,
                            startError = if (profileRequired) null else error.userMessage,
                            startQuota = quota,
                        )
                    }
                }
            }
        }
    }

    fun onStartedHandled() {
        _state.update { it.copy(startedSessionId = null) }
    }

    fun onCompletedHandled() {
        _state.update { it.copy(completedSessionId = null) }
    }
}

@Composable
fun DiagnosticIntroScreen(
    onBack: () -> Unit,
    onSkip: () -> Unit,
    onStarted: (String) -> Unit,
    onOpenResult: (String) -> Unit,
    onOpenGoal: (ExamType) -> Unit,
    onOpenBilling: () -> Unit = {},
) {
    val vm: DiagnosticIntroViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var showRestartDialog by remember { mutableStateOf(false) }

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }
    LaunchedEffect(state.startedSessionId) {
        state.startedSessionId?.let { id ->
            vm.onStartedHandled()
            onStarted(id)
        }
    }
    LaunchedEffect(state.completedSessionId) {
        state.completedSessionId?.let { id ->
            vm.onCompletedHandled()
            onOpenResult(id)
        }
    }
    LaunchedEffect(state.needProfile) {
        if (state.needProfile) {
            onOpenGoal(state.profile?.examType ?: ExamType.OGE)
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .windowInsetsPadding(WindowInsets.systemBars),
    ) {
        EtTopBar(title = "Диагностика", onBack = onBack)
        when {
            state.loading -> FullScreenLoading(Modifier.weight(1f), label = "Проверяем, есть ли активная диагностика…")
            state.loadError != null -> Column(
                modifier = Modifier.weight(1f).padding(horizontal = Space.x4),
                verticalArrangement = Arrangement.Center,
            ) {
                AppErrorView(
                    error = state.loadError!!,
                    onRetry = vm::load,
                    title = "Не удалось загрузить диагностику",
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            else -> {
                val profile = state.profile
                val examLabel = profile?.examType?.label ?: "ОГЭ"
                val resumable = state.activeSessionId != null
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .verticalScroll(rememberScrollState())
                        .padding(horizontal = Space.x4),
                ) {
                    Spacer(Modifier.height(Space.x2))
                    Surface(
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(24.dp),
                        color = colors.primaryContainer,
                    ) {
                        Column(
                            modifier = Modifier.padding(20.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(72.dp)
                                    .clip(RoundedCornerShape(22.dp))
                                    .background(colors.primary),
                                contentAlignment = Alignment.Center,
                            ) {
                                ExamMark(
                                    size = 52.dp,
                                    containerColor = colors.primary,
                                    lineColor = colors.onPrimary,
                                    sparkColor = colors.accentContainer,
                                )
                            }
                            Spacer(Modifier.height(14.dp))
                            PillTag(
                                text = "${examLabel} · Математика",
                                containerColor = colors.onPrimary.copy(alpha = 0.12f),
                                contentColor = colors.onPrimaryContainer,
                            )
                            Spacer(Modifier.height(12.dp))
                            Text(
                                text = "Проверь, с чего начать",
                                style = MaterialTheme.typography.headlineSmall,
                                color = colors.onPrimaryContainer,
                                textAlign = TextAlign.Center,
                            )
                            Spacer(Modifier.height(8.dp))
                            Text(
                                text = "Диагностика адаптируется под твои ответы: задания подбираются по уровню. Правильность покажем только в конце — без оценок и сравнений.",
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onPrimaryContainer.copy(alpha = 0.85f),
                                textAlign = TextAlign.Center,
                            )
                            Spacer(Modifier.height(14.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                PillTag(
                                    text = "до 10 вопросов",
                                    icon = Icons.Rounded.AutoAwesome,
                                    containerColor = colors.surface.copy(alpha = 0.75f),
                                    contentColor = colors.onSurface,
                                )
                                PillTag(
                                    text = "15 минут",
                                    icon = Icons.Rounded.Schedule,
                                    containerColor = colors.surface.copy(alpha = 0.75f),
                                    contentColor = colors.onSurface,
                                )
                            }
                        }
                    }
                    Spacer(Modifier.height(Space.x5))

                    Text("Как это устроено", style = MaterialTheme.typography.titleMedium, color = colors.onSurface)
                    Spacer(Modifier.height(Space.x3))
                    RuleRow(
                        icon = Icons.Rounded.AutoAwesome,
                        title = "Адаптивные задания",
                        text = "Сначала покрываем темы, а сложность подстраивается под твои ответы — не будет ни слишком просто, ни безнадёжно сложно.",
                    )
                    RuleRow(
                        icon = Icons.Rounded.Timer,
                        title = "15 минут на всё",
                        text = "Таймер не останавливается. Если выйдешь, время продолжит идти — вернуться можно, пока оно не закончилось.",
                    )
                    RuleRow(
                        icon = Icons.Rounded.Check,
                        title = "Без оценки в журнал",
                        text = "Результат нужен только для плана: он покажет сильные темы и зоны роста. Ошибки здесь — часть маршрута.",
                    )
                    RuleRow(
                        icon = Icons.Rounded.Lock,
                        title = "Честно и без давления",
                        text = "Это не экзамен. Отвечай так, как думаешь: чем точнее ответы, тем полезнее будет план.",
                    )

                    if (resumable) {
                        Spacer(Modifier.height(Space.x4))
                        NoticeBanner(
                            text = "У тебя есть незавершённая диагностика. Таймер продолжает идти — вернись и закончи, пока есть время.",
                            tone = NoticeTone.WARNING,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                    if (state.startQuota != null) {
                        Spacer(Modifier.height(Space.x3))
                        QuotaInfoBanner(quota = state.startQuota, onUpgrade = onOpenBilling, modifier = Modifier.fillMaxWidth())
                    } else if (state.startError != null) {
                        Spacer(Modifier.height(Space.x3))
                        AppInlineError(
                            message = state.startError.orEmpty(),
                            onRetry = { vm.start() },
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                    Spacer(Modifier.height(Space.x5))
                    Text(
                        text = "После диагностики мы соберём персональный план и покажем, какие темы подтянуть первыми. Занимает около 15 минут.",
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
                        if (resumable) {
                            PrimaryButton(
                                text = "Продолжить диагностику",
                                onClick = { onStarted(state.activeSessionId!!) },
                                loading = state.starting,
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Spacer(Modifier.height(Space.x1))
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.Center,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                EtTextButton(
                                    text = "Начать заново",
                                    icon = Icons.Rounded.Refresh,
                                    onClick = { showRestartDialog = true },
                                    enabled = !state.starting,
                                )
                                EtTextButton(text = "Позже", onClick = onSkip, enabled = !state.starting)
                            }
                        } else {
                            PrimaryButton(
                                text = "Начать диагностику",
                                onClick = { vm.start() },
                                loading = state.starting,
                                enabled = !state.starting,
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Spacer(Modifier.height(Space.x1))
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.Center,
                            ) {
                                SecondaryButton(
                                    text = "Позже, к главной",
                                    onClick = onSkip,
                                    enabled = !state.starting,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    if (showRestartDialog) {
        EtDialog(
            title = "Начать диагностику заново?",
            message = "Текущая попытка будет отменена, а таймер начнётся с 15 минут. Ответы прошлой попытки не попадут в результат.",
            confirmLabel = "Начать заново",
            onConfirm = {
                showRestartDialog = false
                vm.start(forceNew = true)
            },
            onDismiss = { showRestartDialog = false },
            destructive = true,
        )
    }
}

@Composable
private fun RuleRow(icon: ImageVector, title: String, text: String) {
    val colors = ExamTheme.colors
    Row(
        modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Box(
            modifier = Modifier
                .size(40.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(colors.surfaceVariant),
            contentAlignment = Alignment.Center,
        ) {
            Icon(icon, contentDescription = null, tint = colors.primary, modifier = Modifier.size(20.dp))
        }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleSmall, color = colors.onSurface, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(2.dp))
            Text(text, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
        }
    }
}
