package ru.examtutor.feature.onboarding

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CalendarToday
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SelectableDates
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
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
import ru.examtutor.core.design.EtDialog
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.ProfileUpdate
import ru.examtutor.domain.model.fieldIssues
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.domain.repository.ProfileRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.domain.util.ExamRules
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.FullScreenLoading
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import javax.inject.Inject
import kotlin.math.roundToInt

data class GoalState(
    val loading: Boolean = false,
    val saving: Boolean = false,
    val examType: ExamType = ExamType.OGE,
    val targetScore: Int = 24,
    val examDate: LocalDate? = null,
    val dailyMinutes: Int = 45,
    val initialExamType: ExamType? = null,
    val initialDiagnosticCompleted: Boolean = false,
    val targetError: String? = null,
    val dateError: String? = null,
    val dailyError: String? = null,
    val generalError: String? = null,
    val saved: Boolean = false,
)

@HiltViewModel
class GoalSetupViewModel @Inject constructor(
    private val authRepository: AuthRepository,
    private val profileRepository: ProfileRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    val editMode: Boolean = savedStateHandle.get<String>("edit") == "true"
    private val argExam: ExamType = ExamType.fromApi(savedStateHandle.get<String>("exam")) ?: ExamType.OGE
    val today: LocalDate = LocalDate.now()

    private val _state = MutableStateFlow(
        GoalState(
            loading = editMode,
            examType = argExam,
            targetScore = ExamRules.defaultTarget(argExam),
            examDate = ExamRules.defaultExamDate(today),
            dailyMinutes = ExamRules.defaultDailyMinutes(),
        ),
    )
    val state: StateFlow<GoalState> = _state.asStateFlow()

    init {
        if (editMode) loadProfile()
    }

    fun loadProfile() {
        _state.update { it.copy(loading = true, generalError = null) }
        viewModelScope.launch {
            when (val result = authRepository.me()) {
                is AppResult.Success -> {
                    val profile = result.data.profile
                    if (profile != null) {
                        _state.update {
                            it.copy(
                                loading = false,
                                examType = profile.examType,
                                targetScore = profile.targetScore.coerceIn(ExamRules.scoreRange(profile.examType)),
                                examDate = profile.examDate,
                                dailyMinutes = profile.dailyMinutes,
                                initialExamType = profile.examType,
                                initialDiagnosticCompleted = profile.diagnosticCompleted,
                            )
                        }
                    } else {
                        _state.update { it.copy(loading = false, initialExamType = argExam) }
                    }
                }
                is AppResult.Failure -> _state.update { it.copy(loading = false, generalError = result.error.userMessage) }
            }
        }
    }

    fun setExamType(type: ExamType) {
        _state.update { current ->
            val range = ExamRules.scoreRange(type)
            current.copy(
                examType = type,
                targetScore = if (current.initialExamType == null && current.targetScore == ExamRules.defaultTarget(current.examType)) {
                    ExamRules.defaultTarget(type)
                } else {
                    current.targetScore.coerceIn(range)
                },
                targetError = null,
                generalError = null,
            )
        }
    }

    fun setTarget(value: Int) {
        val range = ExamRules.scoreRange(_state.value.examType)
        _state.update { it.copy(targetScore = value.coerceIn(range), targetError = null, generalError = null) }
    }

    fun setExamDate(date: LocalDate?) {
        _state.update { it.copy(examDate = date, dateError = null, generalError = null) }
    }

    fun setDailyMinutes(minutes: Int) {
        _state.update { it.copy(dailyMinutes = minutes, dailyError = null, generalError = null) }
    }

    fun save() {
        val current = _state.value
        if (current.saving || current.loading) return
        val targetError = ExamRules.validateTarget(current.examType, current.targetScore)
        val dateError = ExamRules.validateExamDate(current.examDate, today)
        val dailyError = ExamRules.validateDailyMinutes(current.dailyMinutes)
        if (targetError != null || dateError != null || dailyError != null) {
            _state.update { it.copy(targetError = targetError, dateError = dateError, dailyError = dailyError) }
            return
        }
        _state.update { it.copy(saving = true, generalError = null, targetError = null, dateError = null, dailyError = null) }
        viewModelScope.launch {
            val result = profileRepository.updateProfile(
                ProfileUpdate(
                    examType = current.examType,
                    subjectCode = "math",
                    targetScore = current.targetScore,
                    examDate = current.examDate,
                    dailyMinutes = current.dailyMinutes,
                ),
            )
            when (result) {
                is AppResult.Success -> _state.update { it.copy(saving = false, saved = true) }
                is AppResult.Failure -> {
                    val error = result.error
                    val issues = error.fieldIssues()
                    fun issueFor(vararg names: String): String? =
                        issues.firstOrNull { issue -> names.any { issue.field.endsWith(it) } }?.message
                    val targetErr = issueFor("target_score")
                    val dateErr = issueFor("exam_date")
                    val dailyErr = issueFor("daily_minutes")
                    _state.update {
                        it.copy(
                            saving = false,
                            targetError = targetErr,
                            dateError = dateErr,
                            dailyError = dailyErr,
                            generalError = if (targetErr == null && dateErr == null && dailyErr == null) error.userMessage else null,
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun GoalSetupScreen(
    onBack: () -> Unit,
    onSaved: () -> Unit,
) {
    val vm: GoalSetupViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var showDatePicker by remember { mutableStateOf(false) }
    var showExamChangeDialog by remember { mutableStateOf(false) }

    LaunchedEffect(state.saved) { if (state.saved) onSaved() }

    val requestSave: () -> Unit = {
        val examChanged = state.initialExamType != null && state.initialExamType != state.examType
        if (examChanged && state.initialDiagnosticCompleted) {
            showExamChangeDialog = true
        } else {
            vm.save()
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .windowInsetsPadding(WindowInsets.systemBars.union(WindowInsets.ime)),
    ) {
        EtTopBar(title = if (vm.editMode) "Цель подготовки" else "Шаг 3 из 3", onBack = onBack)
        if (state.loading) {
            FullScreenLoading(Modifier.weight(1f), label = "Загружаем профиль…")
        } else {
            Column(
                modifier = Modifier
                    .weight(1f)
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = Space.x4),
            ) {
                Spacer(Modifier.height(Space.x2))
                Text(
                    text = if (vm.editMode) "Изменить цель" else "Настроим цель",
                    style = MaterialTheme.typography.headlineLarge,
                    color = colors.onSurface,
                )
                Spacer(Modifier.height(Space.x2))
                Text(
                    text = "Цель — ориентир, а не обещание балла. Её можно изменить в профиле в любой момент.",
                    style = MaterialTheme.typography.bodyLarge,
                    color = colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(Space.x5))

                if (state.generalError != null) {
                    AppInlineError(
                        message = state.generalError.orEmpty(),
                        modifier = Modifier.fillMaxWidth(),
                        onRetry = requestSave,
                    )
                    Spacer(Modifier.height(Space.x3))
                }

                // --- Exam ----------------------------------------------------------------
                Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                    FilterPill(
                        text = "ОГЭ · 9 класс",
                        selected = state.examType == ExamType.OGE,
                        onClick = { vm.setExamType(ExamType.OGE) },
                        enabled = !state.saving,
                    )
                    FilterPill(
                        text = "ЕГЭ · профиль",
                        selected = state.examType == ExamType.EGE,
                        onClick = { vm.setExamType(ExamType.EGE) },
                        enabled = !state.saving,
                    )
                }
                Spacer(Modifier.height(Space.x4))

                // --- Target score --------------------------------------------------------
                val range = ExamRules.scoreRange(state.examType)
                val targetContainer = colors.surface
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(20.dp),
                    color = targetContainer,
                    border = BorderStroke(1.dp, colors.outlineVariant),
                ) {
                    Column(Modifier.padding(16.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.Flag, contentDescription = null, tint = colors.accent, modifier = Modifier.size(20.dp))
                            Spacer(Modifier.width(8.dp))
                            Text("Целевой балл", style = MaterialTheme.typography.titleSmall, color = colors.onSurface, modifier = Modifier.weight(1f))
                            Text(
                                text = if (state.examType == ExamType.OGE) "первичные баллы ОГЭ" else "первичные баллы ЕГЭ",
                                style = MaterialTheme.typography.labelMedium,
                                color = colors.muted,
                            )
                        }
                        Spacer(Modifier.height(12.dp))
                        Row(verticalAlignment = Alignment.Bottom) {
                            Text(
                                text = "${state.targetScore}",
                                style = MaterialTheme.typography.displayMedium,
                                color = colors.primary,
                                fontWeight = FontWeight.Bold,
                            )
                            Spacer(Modifier.width(8.dp))
                            Text(
                                text = "из ${range.last}",
                                style = MaterialTheme.typography.titleMedium,
                                color = colors.muted,
                                modifier = Modifier.padding(bottom = 5.dp),
                            )
                            Spacer(Modifier.weight(1f))
                            Text(
                                text = "цель",
                                style = MaterialTheme.typography.labelMedium,
                                color = colors.muted,
                                modifier = Modifier.padding(bottom = 6.dp),
                            )
                        }
                        Slider(
                            value = state.targetScore.toFloat(),
                            onValueChange = { vm.setTarget(it.roundToInt()) },
                            valueRange = range.first.toFloat()..range.last.toFloat(),
                            steps = (range.last - range.first - 1).coerceAtLeast(0),
                            enabled = !state.saving,
                            colors = SliderDefaults.colors(
                                thumbColor = colors.primary,
                                activeTrackColor = colors.primary,
                                inactiveTrackColor = colors.outlineVariant,
                                activeTickColor = colors.primary.copy(alpha = 0.5f),
                                inactiveTickColor = colors.outlineVariant,
                            ),
                        )
                        Row {
                            Text("${range.first}", style = MaterialTheme.typography.labelMedium, color = colors.muted)
                            Spacer(Modifier.weight(1f))
                            Text("${range.last}", style = MaterialTheme.typography.labelMedium, color = colors.muted)
                        }
                        if (state.targetError != null) {
                            Spacer(Modifier.height(6.dp))
                            Text(state.targetError.orEmpty(), style = MaterialTheme.typography.labelMedium, color = colors.error)
                        }
                        Spacer(Modifier.height(8.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                            ExamRules.scorePresets(state.examType).forEach { preset ->
                                FilterPill(
                                    text = "$preset",
                                    selected = state.targetScore == preset,
                                    onClick = { vm.setTarget(preset) },
                                    enabled = !state.saving,
                                )
                            }
                        }
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "Можно выбрать любое целое значение от ${range.first} до ${range.last}.",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                        )
                    }
                }
                Spacer(Modifier.height(Space.x4))

                // --- Exam date -----------------------------------------------------------
                val today = vm.today
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(20.dp),
                    color = colors.surface,
                    border = BorderStroke(1.dp, colors.outlineVariant),
                ) {
                    Column(Modifier.padding(16.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.CalendarToday, contentDescription = null, tint = colors.secondary, modifier = Modifier.size(20.dp))
                            Spacer(Modifier.width(8.dp))
                            Text("Дата экзамена", style = MaterialTheme.typography.titleSmall, color = colors.onSurface, modifier = Modifier.weight(1f))
                            Text("необязательно", style = MaterialTheme.typography.labelMedium, color = colors.muted)
                        }
                        Spacer(Modifier.height(12.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                            listOf(3, 6, 9).forEach { months ->
                                val presetDate = today.plusMonths(months.toLong())
                                FilterPill(
                                    text = "+$months мес.",
                                    selected = state.examDate == presetDate,
                                    onClick = { vm.setExamDate(presetDate) },
                                    enabled = !state.saving,
                                )
                            }
                        }
                        Spacer(Modifier.height(Space.x1))
                        Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                            FilterPill(
                                text = "Без даты",
                                selected = state.examDate == null,
                                onClick = { vm.setExamDate(null) },
                                enabled = !state.saving,
                            )
                            FilterPill(
                                text = "Выбрать день",
                                selected = state.examDate != null && state.examDate != today.plusMonths(3) &&
                                    state.examDate != today.plusMonths(6) && state.examDate != today.plusMonths(9),
                                onClick = { showDatePicker = true },
                                enabled = !state.saving,
                                icon = Icons.Rounded.CalendarToday,
                            )
                        }
                        Spacer(Modifier.height(Space.x2))
                        Surface(
                            onClick = { showDatePicker = true },
                            enabled = !state.saving,
                            modifier = Modifier.fillMaxWidth(),
                            shape = RoundedCornerShape(14.dp),
                            color = colors.surfaceVariant,
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Icon(Icons.Rounded.CalendarToday, contentDescription = null, tint = colors.onSurfaceVariant, modifier = Modifier.size(18.dp))
                                Spacer(Modifier.width(10.dp))
                                Column(Modifier.weight(1f)) {
                                    Text(
                                        text = state.examDate?.let { DateText.formatDateRu(it) } ?: "Без дедлайна",
                                        style = MaterialTheme.typography.titleSmall,
                                        color = colors.onSurface,
                                    )
                                    state.examDate?.let { date ->
                                        val days = DateText.daysUntil(date, today)
                                        if (days != null) {
                                            Text(
                                                text = if (days > 0) "до экзамена $days ${ru.examtutor.domain.util.ReadinessText.plural(days.toInt(), "день", "дня", "дней")}" else "Дата уже наступила",
                                                style = MaterialTheme.typography.bodySmall,
                                                color = colors.muted,
                                            )
                                        }
                                    }
                                }
                                Icon(Icons.Rounded.ChevronRight, contentDescription = null, tint = colors.muted, modifier = Modifier.size(20.dp))
                            }
                        }
                        if (state.dateError != null) {
                            Spacer(Modifier.height(6.dp))
                            Text(state.dateError.orEmpty(), style = MaterialTheme.typography.labelMedium, color = colors.error)
                        }
                        Spacer(Modifier.height(6.dp))
                        Text(
                            text = "Дата в будущем, не позже чем через 2 года. Без даты план будет без дедлайна.",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                        )
                    }
                }
                Spacer(Modifier.height(Space.x4))

                // --- Daily minutes -------------------------------------------------------
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(20.dp),
                    color = colors.surface,
                    border = BorderStroke(1.dp, colors.outlineVariant),
                ) {
                    Column(Modifier.padding(16.dp)) {
                        Text("Сколько времени в день?", style = MaterialTheme.typography.titleSmall, color = colors.onSurface)
                        Spacer(Modifier.height(4.dp))
                        Text("План подстроится под твой ритм. Допустимо от 15 до 240 минут.", style = MaterialTheme.typography.bodySmall, color = colors.muted)
                        Spacer(Modifier.height(12.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                            ExamRules.DAILY_MINUTE_PRESETS.forEach { minutes ->
                                FilterPill(
                                    text = "$minutes мин",
                                    selected = state.dailyMinutes == minutes,
                                    onClick = { vm.setDailyMinutes(minutes) },
                                    enabled = !state.saving,
                                )
                            }
                        }
                        if (state.dailyError != null) {
                            Spacer(Modifier.height(6.dp))
                            Text(state.dailyError.orEmpty(), style = MaterialTheme.typography.labelMedium, color = colors.error)
                        }
                    }
                }
                Spacer(Modifier.height(Space.x4))

                // --- Summary -------------------------------------------------------------
                Surface(
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(16.dp),
                    color = colors.primaryContainer,
                ) {
                    Column(Modifier.padding(14.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.Check, contentDescription = null, tint = colors.onPrimaryContainer, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(8.dp))
                            Text("Твой выбор", style = MaterialTheme.typography.labelLarge, color = colors.onPrimaryContainer)
                        }
                        Spacer(Modifier.height(6.dp))
                        Text(
                            text = buildString {
                                append(state.examType.label)
                                if (state.examType == ExamType.EGE) append(" · профиль")
                                append(" · цель ${state.targetScore} ")
                                append(if (state.examType == ExamType.OGE) "балл" else "баллов")
                                append(" · ${state.dailyMinutes} мин в день")
                                state.examDate?.let { date ->
                                    append(" · ${DateText.formatDateRu(date)}")
                                }
                            },
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onPrimaryContainer,
                        )
                    }
                }
                Spacer(Modifier.height(Space.x5))

                if (!vm.editMode) {
                    Text(
                        text = "Дальше — короткая диагностика: до 10 вопросов за 15 минут. Она покажет сильные темы и поможет собрать личный план.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(Space.x4))
                }
                PrimaryButton(
                    text = if (vm.editMode) "Сохранить изменения" else "Сохранить и продолжить",
                    onClick = requestSave,
                    loading = state.saving,
                    enabled = !state.saving,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(Space.x6))
            }
        }
    }

    if (showDatePicker) {
        val today = vm.today
        val pickerState = rememberDatePickerState(
            initialSelectedDateMillis = state.examDate?.atStartOfDay(ZoneOffset.UTC)?.toInstant()?.toEpochMilli(),
            selectableDates = remember(today) {
                object : SelectableDates {
                    override fun isSelectableDate(utcTimeMillis: Long): Boolean {
                        val date = Instant.ofEpochMilli(utcTimeMillis).atZone(ZoneOffset.UTC).toLocalDate()
                        return date.isAfter(today) && !date.isAfter(today.plusYears(2))
                    }

                    override fun isSelectableYear(year: Int): Boolean =
                        year in today.year..today.plusYears(2).year
                }
            },
        )
        DatePickerDialog(
            onDismissRequest = { showDatePicker = false },
            confirmButton = {
                TextButton(onClick = {
                    pickerState.selectedDateMillis?.let { millis ->
                        vm.setExamDate(Instant.ofEpochMilli(millis).atZone(ZoneOffset.UTC).toLocalDate())
                    }
                    showDatePicker = false
                }) { Text("Готово", style = MaterialTheme.typography.labelLarge) }
            },
            dismissButton = {
                TextButton(onClick = { showDatePicker = false }) { Text("Отмена", style = MaterialTheme.typography.labelLarge) }
            },
            shape = RoundedCornerShape(24.dp),
        ) {
            DatePicker(
                state = pickerState,
                title = {
                    Text(
                        text = "Дата экзамена",
                        style = MaterialTheme.typography.titleMedium,
                        color = colors.onSurface,
                        modifier = Modifier.padding(start = 24.dp, top = 16.dp),
                    )
                },
                headline = null,
                showModeToggle = false,
            )
        }
    }

    if (showExamChangeDialog) {
        EtDialog(
            title = "Сменить экзамен?",
            message = "Смена экзамена сбросит диагностику и архивный план. Придётся пройти диагностику заново. Продолжить?",
            confirmLabel = "Сменить экзамен",
            onConfirm = {
                showExamChangeDialog = false
                vm.save()
            },
            onDismiss = { showExamChangeDialog = false },
            destructive = true,
        )
    }
}
