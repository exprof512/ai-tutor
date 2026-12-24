package ru.examtutor.feature.parent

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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Logout
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.SettingsBrightness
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
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ThemeMode
import ru.examtutor.domain.model.User
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.domain.repository.ProfileRepository
import ru.examtutor.domain.repository.UserPreferencesRepository
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.FullScreenLoading
import ru.examtutor.feature.components.ParentScaffold
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.family.FamilySection
import ru.examtutor.feature.navigation.ParentTab
import javax.inject.Inject

data class ParentProfileUiState(
    val loading: Boolean = true,
    val user: User? = null,
    val themeMode: ThemeMode = ThemeMode.SYSTEM,
    val error: AppError? = null,
    val actionError: String? = null,
    val logoutBusy: Boolean = false,
    val deleteBusy: Boolean = false,
)

@HiltViewModel
class ParentProfileViewModel @Inject constructor(
    private val authRepository: AuthRepository,
    private val profileRepository: ProfileRepository,
    private val preferences: UserPreferencesRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(ParentProfileUiState())
    val state: StateFlow<ParentProfileUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        _state.update { it.copy(loading = it.user == null, error = null) }
        viewModelScope.launch {
            when (val result = authRepository.me()) {
                is AppResult.Success -> {
                    val theme = runCatching { preferences.themeMode() }.getOrDefault(ThemeMode.SYSTEM)
                    _state.update { it.copy(loading = false, user = result.data, themeMode = theme, error = null) }
                }
                is AppResult.Failure -> _state.update { it.copy(loading = false, error = result.error) }
            }
        }
    }

    fun refresh() {
        viewModelScope.launch {
            when (val result = authRepository.me()) {
                is AppResult.Success -> _state.update { it.copy(user = result.data, error = null) }
                is AppResult.Failure -> Unit
            }
        }
    }

    fun setTheme(mode: ThemeMode) {
        _state.update { it.copy(themeMode = mode) }
        viewModelScope.launch { runCatching { preferences.setThemeMode(mode) } }
    }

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
                is AppResult.Failure -> _state.update { it.copy(deleteBusy = false, actionError = result.error.userMessage) }
            }
        }
    }

    fun clearActionError() = _state.update { it.copy(actionError = null) }
}

@Composable
fun ParentProfileScreen(
    onTab: (ParentTab) -> Unit,
    onLoggedOut: () -> Unit,
    onAccountDeleted: () -> Unit,
    onOpenSupport: () -> Unit,
) {
    val vm: ParentProfileViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var showDeleteDialog by remember { mutableStateOf(false) }

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }

    ParentScaffold(current = ParentTab.PROFILE, onSelect = onTab) { padding ->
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
                    LazyColumn(
                        modifier = Modifier.fillMaxSize(),
                        contentPadding = PaddingValues(bottom = Space.x8),
                        verticalArrangement = Arrangement.spacedBy(Space.x3),
                    ) {
                        item(key = "header") {
                            ScreenHeader(
                                title = "Профиль родителя",
                                subtitle = "Настройки кабинета и доступ к данным детей.",
                            )
                        }
                        if (state.actionError != null) {
                            item(key = "action-error") {
                                AppInlineError(
                                    message = state.actionError.orEmpty(),
                                    onRetry = vm::clearActionError,
                                    retryLabel = "Скрыть",
                                    modifier = Modifier.padding(horizontal = Space.x4),
                                )
                            }
                        }
                        item(key = "profile") {
                            ExamCard(modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Box(
                                        modifier = Modifier.size(64.dp).clip(CircleShape).background(colors.primaryContainer),
                                        contentAlignment = Alignment.Center,
                                    ) {
                                        Text(
                                            text = user.displayName.trim().take(1).uppercase().ifBlank { "Р" },
                                            style = MaterialTheme.typography.headlineMedium,
                                            color = colors.onPrimaryContainer,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                    Spacer(Modifier.width(14.dp))
                                    Column(Modifier.weight(1f)) {
                                        Text(text = user.displayName, style = MaterialTheme.typography.titleLarge, color = colors.onSurface)
                                        Spacer(Modifier.height(2.dp))
                                        Text(text = user.email, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                                        Spacer(Modifier.height(6.dp))
                                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                            PillTag(text = "Родитель", containerColor = colors.primaryContainer, contentColor = colors.onPrimaryContainer)
                                            PillTag(text = "ЭкзамТьютор")
                                        }
                                    }
                                }
                                Spacer(Modifier.height(10.dp))
                                Text(
                                    text = "Родительский аккаунт не проходит диагностику и план. Доступ к данным ребёнка появляется только после его явного подтверждения и действует, пока привязка активна.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = colors.onSurfaceVariant,
                                )
                            }
                        }
                        item(key = "family") {
                            FamilySection(
                                modifier = Modifier.padding(horizontal = Space.x4),
                                onOpenSupport = onOpenSupport,
                            )
                        }
                        item(key = "notifications-note") {
                            ExamCard(modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Icon(Icons.Rounded.Notifications, contentDescription = null, tint = colors.primary, modifier = Modifier.size(22.dp))
                                    Spacer(Modifier.width(8.dp))
                                    Text(
                                        text = "УВЕДОМЛЕНИЯ",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = colors.muted,
                                    )
                                }
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    text = "Уведомления о диагностике ребёнка, решённых заданиях, ответах поддержки и привязке приходят автоматически. Разрешение «уведомления» и остальные настройки доступа меняет только ученик — родитель может лишь отозвать привязку.",
                                    style = MaterialTheme.typography.bodyMedium,
                                    color = colors.onSurfaceVariant,
                                )
                            }
                        }
                        item(key = "theme") {
                            ExamCard(modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4)) {
                                Text(text = "ОФОРМЛЕНИЕ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                                Spacer(Modifier.height(6.dp))
                                ThemeMode.entries.forEach { mode ->
                                    val selected = state.themeMode == mode
                                    Surface(
                                        onClick = { vm.setTheme(mode) },
                                        modifier = Modifier.fillMaxWidth().padding(vertical = 3.dp),
                                        shape = RoundedCornerShape(14.dp),
                                        color = if (selected) colors.primaryContainer else Color.Transparent,
                                    ) {
                                        Row(
                                            modifier = Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 2.dp),
                                            verticalAlignment = Alignment.CenterVertically,
                                        ) {
                                            RadioButton(selected = selected, onClick = null)
                                            Spacer(Modifier.width(4.dp))
                                            Icon(
                                                imageVector = parentThemeIcon(mode),
                                                contentDescription = null,
                                                tint = if (selected) colors.onPrimaryContainer else colors.onSurfaceVariant,
                                                modifier = Modifier.size(20.dp),
                                            )
                                            Spacer(Modifier.width(10.dp))
                                            Text(
                                                text = parentThemeLabel(mode),
                                                style = MaterialTheme.typography.bodyLarge,
                                                color = if (selected) colors.onPrimaryContainer else colors.onSurface,
                                                modifier = Modifier.weight(1f),
                                            )
                                        }
                                    }
                                }
                            }
                        }
                        item(key = "account") {
                            ExamCard(modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4)) {
                                Text(text = "АККАУНТ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    text = "Выйти можно на этом устройстве. Удаление аккаунта стирает профиль родителя, привязки и настройки без возможности восстановления.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = colors.onSurfaceVariant,
                                )
                                Spacer(Modifier.height(10.dp))
                                SecondaryButton(
                                    text = "Выйти из аккаунта",
                                    onClick = { vm.logout(onLoggedOut) },
                                    modifier = Modifier.fillMaxWidth(),
                                    loading = state.logoutBusy,
                                    enabled = !state.deleteBusy,
                                    icon = Icons.Rounded.Logout,
                                )
                                Spacer(Modifier.height(6.dp))
                                EtTextButton(
                                    text = "Удалить аккаунт",
                                    onClick = { showDeleteDialog = true },
                                    modifier = Modifier.fillMaxWidth(),
                                    destructive = true,
                                    enabled = !state.logoutBusy && !state.deleteBusy,
                                    icon = Icons.Rounded.DeleteOutline,
                                )
                            }
                        }
                        item(key = "privacy") {
                            ExamCard(modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4)) {
                                Text(text = "О ДОСТУПЕ И ПРИВАТНОСТИ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    text = "Родитель видит только данные ребёнка с активной привязкой и только в пределах разрешений. Чужие данные недоступны. Ученик может в любой момент закрыть историю занятий или отозвать привязку — доступ пропадёт сразу. Мы не собираем дату рождения, паспортные данные и адрес: только email, имя и учебный прогресс.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = colors.onSurfaceVariant,
                                )
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    text = "Если ответ тьютора кажется ошибочным, напиши в поддержку — выбери тему «Ошибка в ответе ИИ» и опиши, что не так. Мы не прикладываем историю диалога автоматически.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = colors.onSurfaceVariant,
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    if (showDeleteDialog) {
        EtDialog(
            title = "Удалить аккаунт родителя?",
            message = "Это необратимо: профиль родителя, привязки к детям и настройки будут удалены. Учебные данные ученика при этом сохранятся. Восстановить аккаунт не получится.",
            confirmLabel = "Удалить навсегда",
            dismissLabel = "Отмена",
            onConfirm = {
                showDeleteDialog = false
                vm.deleteAccount(onAccountDeleted)
            },
            onDismiss = { if (!state.deleteBusy) showDeleteDialog = false },
            destructive = true,
            loading = state.deleteBusy,
            icon = Icons.Rounded.DeleteOutline,
        )
    }
}

private fun parentThemeLabel(mode: ThemeMode): String = when (mode) {
    ThemeMode.SYSTEM -> "Как в системе"
    ThemeMode.LIGHT -> "Светлая"
    ThemeMode.DARK -> "Тёмная"
}

private fun parentThemeIcon(mode: ThemeMode): ImageVector = when (mode) {
    ThemeMode.SYSTEM -> Icons.Rounded.SettingsBrightness
    ThemeMode.LIGHT -> Icons.Rounded.LightMode
    ThemeMode.DARK -> Icons.Rounded.DarkMode
}
