package ru.examtutor.feature.profile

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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.CreditCard
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Logout
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.SettingsBrightness
import androidx.compose.material.icons.rounded.SupportAgent
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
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
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.Radii
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.ThemeMode
import ru.examtutor.domain.model.User
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.domain.repository.ProfileRepository
import ru.examtutor.domain.repository.UserPreferencesRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.FullScreenLoading
import ru.examtutor.feature.components.InfoValueRow
import ru.examtutor.feature.components.MainScaffold
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.family.FamilySection
import ru.examtutor.feature.navigation.MainTab
import javax.inject.Inject

data class ProfileUiState(
    val loading: Boolean = true,
    val user: User? = null,
    val themeMode: ThemeMode = ThemeMode.SYSTEM,
    val error: AppError? = null,
    val actionError: String? = null,
    val nameSaving: Boolean = false,
    val nameInput: String = "",
    val logoutBusy: Boolean = false,
    val deleteBusy: Boolean = false,
)

@HiltViewModel
class ProfileViewModel @Inject constructor(
    private val authRepository: AuthRepository,
    private val profileRepository: ProfileRepository,
    private val preferences: UserPreferencesRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(ProfileUiState())
    val state: StateFlow<ProfileUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        _state.update { it.copy(loading = it.user == null, error = null) }
        viewModelScope.launch {
            when (val result = authRepository.me()) {
                is AppResult.Success -> {
                    val theme = runCatching { preferences.themeMode() }.getOrDefault(ThemeMode.SYSTEM)
                    _state.update {
                        it.copy(
                            loading = false,
                            user = result.data,
                            themeMode = theme,
                            nameInput = result.data.displayName,
                            error = null,
                        )
                    }
                }
                is AppResult.Failure -> _state.update { it.copy(loading = false, error = result.error) }
            }
        }
    }

    fun refresh() {
        if (_state.value.loading) return
        viewModelScope.launch {
            when (val result = authRepository.me()) {
                is AppResult.Success -> _state.update { it.copy(user = result.data, error = null) }
                is AppResult.Failure -> {
                    if (_state.value.user == null) _state.update { it.copy(error = result.error) }
                }
            }
        }
    }

    fun setTheme(mode: ThemeMode) {
        _state.update { it.copy(themeMode = mode, actionError = null) }
        viewModelScope.launch { runCatching { preferences.setThemeMode(mode) } }
    }

    fun onNameChange(value: String) {
        _state.update { it.copy(nameInput = value.take(60), actionError = null) }
    }

    fun saveName(onDone: () -> Unit) {
        val name = _state.value.nameInput.trim()
        if (name.length < 2) {
            _state.update { it.copy(actionError = "Имя должно содержать минимум 2 символа.") }
            return
        }
        if (_state.value.nameSaving) return
        _state.update { it.copy(nameSaving = true, actionError = null) }
        viewModelScope.launch {
            when (val result = profileRepository.updateDisplayName(name)) {
                is AppResult.Success -> {
                    _state.update { it.copy(nameSaving = false, user = result.data, nameInput = result.data.displayName) }
                    onDone()
                }
                is AppResult.Failure -> _state.update { it.copy(nameSaving = false, actionError = result.error.userMessage) }
            }
        }
    }

    fun clearActionError() = _state.update { it.copy(actionError = null) }

    fun logout(onDone: () -> Unit) {
        if (_state.value.logoutBusy) return
        _state.update { it.copy(logoutBusy = true, actionError = null) }
        viewModelScope.launch {
            runCatching { authRepository.logout() }
            _state.update { it.copy(logoutBusy = false) }
            onDone()
        }
    }

    fun deleteAccount(onDone: () -> Unit) {
        if (_state.value.deleteBusy) return
        _state.update { it.copy(deleteBusy = true, actionError = null) }
        viewModelScope.launch {
            when (val result = profileRepository.deleteAccount()) {
                is AppResult.Success -> {
                    runCatching { preferences.clearAll() }
                    _state.update { it.copy(deleteBusy = false) }
                    onDone()
                }
                is AppResult.Failure -> _state.update {
                    it.copy(deleteBusy = false, actionError = result.error.userMessage)
                }
            }
        }
    }
}

@Composable
fun ProfileScreen(
    onTab: (MainTab) -> Unit,
    onLoggedOut: () -> Unit,
    onAccountDeleted: () -> Unit,
    onEditGoal: (ExamType) -> Unit,
    onChangeExam: () -> Unit,
    onOpenHistory: () -> Unit = {},
    onOpenMistakes: () -> Unit = {},
    onOpenSupport: () -> Unit = {},
    onOpenBilling: () -> Unit = {},
) {
    val vm: ProfileViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var showNameDialog by remember { mutableStateOf(false) }
    var showDeleteDialog by remember { mutableStateOf(false) }

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }

    MainScaffold(current = MainTab.PROFILE, onSelect = onTab) { padding ->
        Box(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
            when {
                state.loading && state.user == null -> FullScreenLoading(label = "Загружаем профиль…")
                state.error != null && state.user == null -> AppErrorView(
                    error = state.error!!,
                    onRetry = vm::load,
                    title = "Не удалось загрузить профиль",
                    modifier = Modifier.fillMaxSize(),
                )
                state.user != null -> {
                    val user = state.user!!
                    ProfileContent(
                        state = state,
                        user = user,
                        onEditGoal = { showNameDialog = false; onEditGoal(user.profile?.examType ?: ExamType.OGE) },
                        onChangeExam = onChangeExam,
                        onOpenHistory = onOpenHistory,
                        onOpenMistakes = onOpenMistakes,
                        onOpenSupport = onOpenSupport,
                        onOpenBilling = onOpenBilling,
                        onOpenName = { vm.onNameChange(user.displayName); showNameDialog = true },
                        onTheme = vm::setTheme,
                        onLogout = { vm.logout(onLoggedOut) },
                        onDelete = { showDeleteDialog = true },
                        onClearError = vm::clearActionError,
                    )
                }
            }
        }
    }

    if (showNameDialog && state.user != null) {
        NameInputDialog(
            value = state.nameInput,
            onValueChange = vm::onNameChange,
            error = state.actionError,
            saving = state.nameSaving,
            onSave = { vm.saveName { showNameDialog = false } },
            onDismiss = { if (!state.nameSaving) showNameDialog = false },
        )
    }

    if (showDeleteDialog) {
        EtDialog(
            title = "Удалить аккаунт?",
            message = "Это необратимо: профиль, результаты диагностики, план, диалоги с тьютором, попытки и статистика будут удалены. Восстановить данные не получится.",
            confirmLabel = "Удалить навсегда",
            dismissLabel = "Отмена",
            onConfirm = { vm.deleteAccount(onAccountDeleted) },
            onDismiss = { if (!state.deleteBusy) showDeleteDialog = false },
            destructive = true,
            loading = state.deleteBusy,
            icon = Icons.Rounded.DeleteOutline,
        )
    }
}

@Composable
private fun NameInputDialog(
    value: String,
    onValueChange: (String) -> Unit,
    error: String?,
    saving: Boolean,
    onSave: () -> Unit,
    onDismiss: () -> Unit,
) {
    val colors = ExamTheme.colors
    if (!saving) {
        // A simple Material dialog with a focused text field. Kept separate from EtDialog.
        androidx.compose.material3.AlertDialog(
            onDismissRequest = onDismiss,
            shape = RoundedCornerShape(Radii.xl),
            containerColor = colors.surface,
            title = { Text("Как тебя называть?", style = MaterialTheme.typography.titleLarge, color = colors.onSurface) },
            text = {
                Column {
                    Text(
                        text = "Имя видно только тебе в приложении. Не указывай фамилию, школу или другие личные данные.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(12.dp))
                    ExamTextField(
                        value = value,
                        onValueChange = onValueChange,
                        label = "Имя",
                        placeholder = "Например, Аня",
                        error = error,
                        enabled = !saving,
                    )
                }
            },
            confirmButton = {
                androidx.compose.material3.TextButton(
                    onClick = onSave,
                    enabled = value.trim().length >= 2 && !saving,
                ) {
                    Text("Сохранить", color = if (value.trim().length >= 2) colors.primary else colors.onDisabled)
                }
            },
            dismissButton = {
                androidx.compose.material3.TextButton(onClick = onDismiss, enabled = !saving) {
                    Text("Отмена", color = colors.onSurfaceVariant)
                }
            },
        )
    }
}

@Composable
private fun ProfileContent(
    state: ProfileUiState,
    user: User,
    onEditGoal: () -> Unit,
    onChangeExam: () -> Unit,
    onOpenHistory: () -> Unit,
    onOpenMistakes: () -> Unit,
    onOpenSupport: () -> Unit,
    onOpenBilling: () -> Unit,
    onOpenName: () -> Unit,
    onTheme: (ThemeMode) -> Unit,
    onLogout: () -> Unit,
    onDelete: () -> Unit,
    onClearError: () -> Unit,
) {
    val colors = ExamTheme.colors
    val profile = user.profile
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(bottom = Space.x8),
        verticalArrangement = Arrangement.spacedBy(Space.x3),
    ) {
        item {
            ScreenHeader(
                title = "Профиль",
                subtitle = "Цель, оформление и твои данные — всё в одном месте.",
            )
        }
        if (state.actionError != null) {
            item {
                AppInlineError(
                    message = state.actionError,
                    onRetry = onClearError,
                    retryLabel = "Скрыть",
                    modifier = Modifier.padding(horizontal = Space.x4),
                )
            }
        }
        item {
            ExamCard(
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(
                        modifier = Modifier
                            .size(64.dp)
                            .clip(CircleShape)
                            .background(colors.primaryContainer),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            text = user.displayName.trim().take(1).uppercase().ifBlank { "У" },
                            style = MaterialTheme.typography.headlineMedium,
                            color = colors.onPrimaryContainer,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                    Spacer(Modifier.width(14.dp))
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = user.displayName,
                            style = MaterialTheme.typography.titleLarge,
                            color = colors.onSurface,
                        )
                        Spacer(Modifier.height(2.dp))
                        Text(
                            text = user.email,
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurfaceVariant,
                        )
                        Spacer(Modifier.height(6.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            PillTag(text = "Ученик", containerColor = colors.primaryContainer, contentColor = colors.onPrimaryContainer)
                            PillTag(text = "ExamTutor · MVP")
                        }
                    }
                }
                Spacer(Modifier.height(12.dp))
                SecondaryButton(
                    text = "Изменить имя",
                    onClick = onOpenName,
                    modifier = Modifier.fillMaxWidth(),
                    icon = Icons.Rounded.Edit,
                )
            }
        }

        item {
            ExamCard(
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
            ) {
                Text(
                    text = "ИСТОРИЯ, ПОДДЕРЖКА И ТАРИФЫ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(4.dp))
                ProfileEntryRow(
                    icon = Icons.Rounded.History,
                    title = "История занятий",
                    subtitle = "Диалоги с тьютором, задания и диагностики",
                    onClick = onOpenHistory,
                )
                ProfileEntryRow(
                    icon = Icons.Rounded.ErrorOutline,
                    title = "Мои ошибки",
                    subtitle = "Что стоит повторить и как исправить",
                    onClick = onOpenMistakes,
                )
                ProfileEntryRow(
                    icon = Icons.Rounded.SupportAgent,
                    title = "Обратная связь и поддержка",
                    subtitle = "Обращения, отзывы и идеи",
                    onClick = onOpenSupport,
                )
                ProfileEntryRow(
                    icon = Icons.Rounded.CreditCard,
                    title = "Подписка и тарифы",
                    subtitle = "Лимиты, цены и история платежей",
                    onClick = onOpenBilling,
                )
            }
        }

        item {
            FamilySection(modifier = Modifier.padding(horizontal = Space.x4))
        }

        item {
            ExamCard(
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = "ЦЕЛЬ ПОДГОТОВКИ",
                        style = MaterialTheme.typography.labelSmall,
                        color = colors.muted,
                        modifier = Modifier.weight(1f),
                    )
                    PillTag(
                        text = profile?.examType?.label ?: "Не выбрана",
                        containerColor = colors.primaryContainer,
                        contentColor = colors.onPrimaryContainer,
                    )
                }
                if (profile == null) {
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = "Профиль пока не заполнен. Выбери экзамен, предмет и цель — и мы построим маршрут подготовки.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(10.dp))
                    PrimaryButton(
                        text = "Настроить подготовку",
                        onClick = onChangeExam,
                        modifier = Modifier.fillMaxWidth(),
                    )
                } else {
                    Spacer(Modifier.height(6.dp))
                    InfoValueRow(label = "Экзамен и предмет", value = profile.examType.fullLabel)
                    InfoValueRow(
                        label = "Целевой балл",
                        value = "${profile.targetScore} ${if (profile.examType == ExamType.OGE) "из 31" else "из 32"} первичных",
                    )
                    InfoValueRow(
                        label = "Дата экзамена",
                        value = profile.examDate?.let { DateText.formatDateRu(it) } ?: "не указана",
                    )
                    InfoValueRow(label = "Время в день", value = "${profile.dailyMinutes} мин")
                    Spacer(Modifier.height(8.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SecondaryButton(
                            text = "Изменить цель",
                            onClick = onEditGoal,
                            modifier = Modifier.weight(1f),
                            icon = Icons.Rounded.Edit,
                        )
                        SecondaryButton(
                            text = "Сменить экзамен",
                            onClick = onChangeExam,
                            modifier = Modifier.weight(1f),
                        )
                    }
                }
            }
        }

        item {
            ExamCard(
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
            ) {
                Text(
                    text = "ОФОРМЛЕНИЕ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(6.dp))
                ThemeMode.entries.forEach { mode ->
                    val selected = state.themeMode == mode
                    Surface(
                        onClick = { onTheme(mode) },
                        modifier = Modifier.fillMaxWidth().padding(vertical = 3.dp),
                        shape = RoundedCornerShape(Radii.md),
                        color = if (selected) colors.primaryContainer else Color.Transparent,
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 2.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            RadioButton(selected = selected, onClick = null)
                            Spacer(Modifier.width(4.dp))
                            Icon(
                                imageVector = themeIcon(mode),
                                contentDescription = null,
                                tint = if (selected) colors.onPrimaryContainer else colors.onSurfaceVariant,
                                modifier = Modifier.size(20.dp),
                            )
                            Spacer(Modifier.width(10.dp))
                            Text(
                                text = themeLabel(mode),
                                style = MaterialTheme.typography.bodyLarge,
                                color = if (selected) colors.onPrimaryContainer else colors.onSurface,
                                modifier = Modifier.weight(1f),
                            )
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
                    text = "АККАУНТ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "Выйти можно на этом устройстве. Удаление аккаунта стирает все учебные данные без возможности восстановления.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(10.dp))
                SecondaryButton(
                    text = "Выйти из аккаунта",
                    onClick = onLogout,
                    modifier = Modifier.fillMaxWidth(),
                    loading = state.logoutBusy,
                    enabled = !state.deleteBusy,
                    icon = Icons.Rounded.Logout,
                )
                Spacer(Modifier.height(6.dp))
                EtTextButton(
                    text = "Удалить аккаунт",
                    onClick = onDelete,
                    modifier = Modifier.fillMaxWidth(),
                    destructive = true,
                    enabled = !state.logoutBusy && !state.deleteBusy,
                    icon = Icons.Rounded.DeleteOutline,
                )
            }
        }

        item {
            ExamCard(
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
            ) {
                Text(
                    text = "О ПРОДУКТЕ И ПРИВАТНОСТИ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    text = "ExamTutor 1.0.0 · MVP\nМатематика · ОГЭ и ЕГЭ (профиль) · материалы ФИПИ 2027",
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurface,
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    text = "Мы храним только email, имя и учебный прогресс. Не указывай в чате фамилию, школу, телефон, адрес и другие личные данные. Диалоги с тьютором используются только для обучения.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    text = "Официальные документы ФИПИ используются с указанием источника. Авторские задания помечены как ExamTutor Original. AI-тьютор может ошибаться: проверяй разбор и сообщай о неточностях.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    text = "Приложение не собирает геолокацию, контакты, фото и платёжные данные.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                )
            }
        }
    }
}

private fun themeLabel(mode: ThemeMode): String = when (mode) {
    ThemeMode.SYSTEM -> "Как в системе"
    ThemeMode.LIGHT -> "Светлая"
    ThemeMode.DARK -> "Тёмная"
}

private fun themeIcon(mode: ThemeMode): ImageVector = when (mode) {
    ThemeMode.SYSTEM -> Icons.Rounded.SettingsBrightness
    ThemeMode.LIGHT -> Icons.Rounded.LightMode
    ThemeMode.DARK -> Icons.Rounded.DarkMode
}

@Composable
private fun ProfileEntryRow(
    icon: ImageVector,
    title: String,
    subtitle: String,
    onClick: () -> Unit,
) {
    val colors = ExamTheme.colors
    Surface(
        onClick = onClick,
        modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp),
        shape = RoundedCornerShape(Radii.md),
        color = Color.Transparent,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = colors.primary,
                modifier = Modifier.size(22.dp),
            )
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(text = title, style = MaterialTheme.typography.bodyLarge, color = colors.onSurface)
                Text(text = subtitle, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
            }
            Icon(
                imageVector = Icons.Rounded.ChevronRight,
                contentDescription = null,
                tint = colors.muted,
                modifier = Modifier.size(20.dp),
            )
        }
    }
}
