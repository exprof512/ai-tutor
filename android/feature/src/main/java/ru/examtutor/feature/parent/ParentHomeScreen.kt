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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.FamilyRestroom
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.PersonAdd
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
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
import ru.examtutor.core.design.EtIconButton
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SectionTitle
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppNotification
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.FamilyChild
import ru.examtutor.domain.model.FamilyLink
import ru.examtutor.domain.repository.FamilyRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.ParentScaffold
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.components.StatusPill
import ru.examtutor.feature.components.StatusTone
import ru.examtutor.feature.navigation.ParentTab
import javax.inject.Inject

private val parentEmailRegex = Regex("^[A-Za-z0-9._%+\\-]+@[A-Za-z0-9.\\-]+\\.[A-Za-z]{2,}$")

data class ParentHomeUiState(
    val loading: Boolean = true,
    val refreshing: Boolean = false,
    val error: AppError? = null,
    val children: List<FamilyChild> = emptyList(),
    val pendingRequests: List<FamilyLink> = emptyList(),
    val notifications: List<AppNotification> = emptyList(),
    val unreadCount: Int = 0,
    val addDialogOpen: Boolean = false,
    val email: String = "",
    val emailError: String? = null,
    val adding: Boolean = false,
    val addError: String? = null,
    val addSuccess: String? = null,
    val actionError: String? = null,
    val cancellingIds: Set<String> = emptySet(),
    val markingAll: Boolean = false,
)

@HiltViewModel
class ParentHomeViewModel @Inject constructor(
    private val repository: FamilyRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(ParentHomeUiState())
    val state: StateFlow<ParentHomeUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        _state.update { it.copy(loading = it.children.isEmpty() && it.notifications.isEmpty(), error = null) }
        viewModelScope.launch {
            coroutineScope {
                val childrenDeferred = async { repository.children() }
                val notificationsDeferred = async { repository.notifications(limit = 20) }
                val linksDeferred = async { repository.links() }
                val children = childrenDeferred.await()
                val notifications = notificationsDeferred.await()
                val links = linksDeferred.await()
                when (children) {
                    is AppResult.Success -> {
                        val childData = children.data
                        val pendingLinks = (links as? AppResult.Success)?.data.orEmpty()
                            .filter { it.isPending && (it.direction == "outgoing" || it.myRole == "parent") }
                        val fromChildren = childData.filter { it.restricted }.mapNotNull { child ->
                            pendingLinks.firstOrNull { it.studentName == child.name || it.studentEmail == child.email }
                        }
                        val pending = (pendingLinks + fromChildren).distinctBy { it.id }
                        val page = (notifications as? AppResult.Success)?.data
                        _state.update {
                            it.copy(
                                loading = false,
                                refreshing = false,
                                error = null,
                                children = childData,
                                pendingRequests = pending,
                                notifications = page?.items ?: it.notifications,
                                unreadCount = maxOf(page?.unreadCount ?: 0, it.unreadCount.takeIf { n -> page == null } ?: 0),
                            )
                        }
                    }
                    is AppResult.Failure -> _state.update {
                        it.copy(loading = false, refreshing = false, error = children.error)
                    }
                }
            }
        }
    }

    fun refresh() {
        val current = _state.value
        if (current.loading || current.refreshing) return
        _state.update { it.copy(refreshing = true, error = null) }
        load()
    }

    fun openAddDialog() = _state.update { it.copy(addDialogOpen = true, email = "", emailError = null, addError = null, addSuccess = null) }
    fun closeAddDialog() {
        if (_state.value.adding) return
        _state.update { it.copy(addDialogOpen = false, emailError = null, addError = null) }
    }

    fun onEmailChange(value: String) = _state.update { it.copy(email = value.take(254), emailError = null, addError = null) }

    fun submitAdd() {
        val current = _state.value
        if (current.adding) return
        val email = current.email.trim().lowercase()
        if (email.isEmpty()) {
            _state.update { it.copy(emailError = "Введи email ученика.") }
            return
        }
        if (!parentEmailRegex.matches(email)) {
            _state.update { it.copy(emailError = "Проверь формат email: например, name@example.com") }
            return
        }
        _state.update { it.copy(adding = true, emailError = null, addError = null) }
        viewModelScope.launch {
            when (val result = repository.requestLink(email)) {
                is AppResult.Success -> {
                    _state.update {
                        it.copy(
                            adding = false,
                            addDialogOpen = false,
                            email = "",
                            addSuccess = "Заявка отправлена. Ученик увидит её у себя и сможет подтвердить привязку или отклонить её.",
                        )
                    }
                    load()
                }
                is AppResult.Failure -> {
                    val error = result.error
                    val code = (error as? AppError.Api)?.code
                    val emailError = when (code) {
                        "student_not_found" -> "Ученик с таким email не найден. Проверь адрес — возможно, он зарегистрирован под другим email."
                        "not_a_student" -> "Этот аккаунт не является учеником."
                        "cannot_link_self" -> "Нельзя отправить заявку самому себе."
                        "link_already_exists", "already_linked", "link_exists" -> "Заявка уже отправлена или привязка уже активна. Проверь список ниже."
                        else -> null
                    }
                    _state.update {
                        it.copy(
                            adding = false,
                            emailError = emailError,
                            addError = if (emailError == null) error.userMessage else null,
                        )
                    }
                    if (code == "link_already_exists" || code == "already_linked" || code == "link_exists") load()
                }
            }
        }
    }

    fun cancelRequest(link: FamilyLink) {
        if (link.id in _state.value.cancellingIds) return
        _state.update { it.copy(cancellingIds = it.cancellingIds + link.id, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.revoke(link.id)) {
                is AppResult.Success -> {
                    _state.update {
                        it.copy(
                            cancellingIds = it.cancellingIds - link.id,
                            pendingRequests = it.pendingRequests.filterNot { p -> p.id == link.id },
                        )
                    }
                    load()
                }
                is AppResult.Failure -> _state.update {
                    it.copy(cancellingIds = it.cancellingIds - link.id, actionError = result.error.userMessage)
                }
            }
        }
    }

    fun markRead(notification: AppNotification) {
        if (notification.isRead) return
        _state.update { state ->
            state.copy(
                notifications = state.notifications.map { if (it.id == notification.id) it.copy(readAt = "now") else it },
                unreadCount = (state.unreadCount - 1).coerceAtLeast(0),
            )
        }
        viewModelScope.launch { repository.markNotificationRead(notification.id) }
    }

    fun markAllRead() {
        if (_state.value.markingAll || _state.value.unreadCount == 0) return
        _state.update { it.copy(markingAll = true, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.markAllNotificationsRead()) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        markingAll = false,
                        notifications = it.notifications.map { n -> n.copy(readAt = n.readAt ?: "now") },
                        unreadCount = 0,
                    )
                }
                is AppResult.Failure -> _state.update { it.copy(markingAll = false, actionError = result.error.userMessage) }
            }
        }
    }

    fun clearMessages() = _state.update { it.copy(addSuccess = null, actionError = null, addError = null) }
}

@Composable
fun ParentHomeScreen(
    onTab: (ParentTab) -> Unit,
    onOpenChild: (String) -> Unit,
) {
    val vm: ParentHomeViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.load() }

    ParentScaffold(current = ParentTab.CHILDREN, onSelect = onTab) { padding ->
        Box(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
            when {
                state.loading && state.children.isEmpty() && state.notifications.isEmpty() -> {
                    Column(Modifier.fillMaxSize()) {
                        ScreenHeader(title = "Кабинет родителя", subtitle = "Прогресс детей — только с их подтверждения и разрешения.")
                        SkeletonCardList(count = 4, showHeader = false)
                    }
                }
                state.error != null && state.children.isEmpty() -> {
                    Column(Modifier.fillMaxSize()) {
                        ScreenHeader(title = "Кабинет родителя", subtitle = "Прогресс детей — только с их подтверждения и разрешения.")
                        AppErrorView(
                            error = state.error!!,
                            onRetry = vm::load,
                            title = "Не удалось загрузить кабинет",
                            modifier = Modifier.fillMaxSize(),
                        )
                    }
                }
                else -> LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(bottom = Space.x8),
                    verticalArrangement = Arrangement.spacedBy(Space.x3),
                ) {
                    item(key = "header") {
                        ScreenHeader(
                            title = "Кабинет родителя",
                            overline = "СЕМЬЯ",
                            subtitle = "Прогресс детей — только с их подтверждения и разрешения.",
                            trailing = {
                                EtIconButton(
                                    icon = Icons.Rounded.Refresh,
                                    contentDescription = "Обновить кабинет",
                                    onClick = vm::refresh,
                                    enabled = !state.refreshing && !state.loading,
                                )
                            },
                        )
                    }
                    if (state.addSuccess != null) {
                        item(key = "add-success") {
                            NoticeBanner(
                                text = state.addSuccess!!,
                                tone = NoticeTone.SUCCESS,
                                actionLabel = "Скрыть",
                                onAction = vm::clearMessages,
                                modifier = Modifier.padding(horizontal = Space.x4),
                            )
                        }
                    }
                    if (state.actionError != null) {
                        item(key = "action-error") {
                            AppInlineError(
                                message = state.actionError.orEmpty(),
                                onRetry = vm::clearMessages,
                                retryLabel = "Скрыть",
                                modifier = Modifier.padding(horizontal = Space.x4),
                            )
                        }
                    }
                    if (state.pendingRequests.isNotEmpty()) {
                        item(key = "pending-title") {
                            SectionTitle(
                                title = "Ожидают подтверждения",
                                overline = "ЗАЯВКИ",
                                modifier = Modifier.padding(horizontal = Space.x4),
                                trailing = { StatusPill(text = "${state.pendingRequests.size}", tone = StatusTone.ACCENT) },
                            )
                        }
                        items(state.pendingRequests, key = { "pending:" + it.id }) { link ->
                            PendingRequestCard(
                                link = link,
                                cancelling = link.id in state.cancellingIds,
                                onCancel = { vm.cancelRequest(link) },
                                modifier = Modifier.padding(horizontal = Space.x4),
                            )
                        }
                    }
                    item(key = "children-title") {
                        SectionTitle(
                            title = "Дети",
                            overline = "ПРОГРЕСС",
                            modifier = Modifier.padding(horizontal = Space.x4),
                            trailing = { StatusPill(text = "${state.children.size}", tone = StatusTone.NEUTRAL) },
                        )
                    }
                    if (state.children.isEmpty()) {
                        item(key = "children-empty") {
                            ExamCard(modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Box(
                                        modifier = Modifier.size(48.dp).clip(CircleShape).background(colors.primaryContainer),
                                        contentAlignment = Alignment.Center,
                                    ) {
                                        Icon(Icons.Rounded.FamilyRestroom, contentDescription = null, tint = colors.onPrimaryContainer, modifier = Modifier.size(26.dp))
                                    }
                                    Spacer(Modifier.width(12.dp))
                                    Column(Modifier.weight(1f)) {
                                        Text("Пока нет привязанных детей", style = MaterialTheme.typography.titleMedium, color = colors.onSurface)
                                        Spacer(Modifier.height(4.dp))
                                        Text(
                                            text = "Добавь ребёнка по email. Мы отправим ему заявку: привязка появится только после того, как ученик сам её подтвердит.",
                                            style = MaterialTheme.typography.bodyMedium,
                                            color = colors.onSurfaceVariant,
                                        )
                                    }
                                }
                                Spacer(Modifier.height(12.dp))
                                PrimaryButton(
                                    text = "Добавить ребёнка",
                                    onClick = vm::openAddDialog,
                                    modifier = Modifier.fillMaxWidth(),
                                    icon = Icons.Rounded.PersonAdd,
                                )
                                Spacer(Modifier.height(8.dp))
                                Text(
                                    text = "Ученик может в любой момент закрыть историю занятий или отозвать привязку — доступ пропадёт сразу. Мы не собираем лишние персональные данные: только email, имя и учебный прогресс.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = colors.muted,
                                )
                            }
                        }
                    } else {
                        items(state.children, key = { "child:" + it.studentId }) { child ->
                            ChildCard(
                                child = child,
                                onClick = { onOpenChild(child.studentId) },
                                modifier = Modifier.padding(horizontal = Space.x4),
                            )
                        }
                        item(key = "add-child") {
                            SecondaryButton(
                                text = "Добавить ребёнка",
                                onClick = vm::openAddDialog,
                                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.x4),
                                icon = Icons.Rounded.PersonAdd,
                            )
                        }
                    }
                    item(key = "notifications-title") {
                        SectionTitle(
                            title = "Уведомления",
                            overline = "СОБЫТИЯ",
                            modifier = Modifier.padding(horizontal = Space.x4),
                            trailing = {
                                if (state.unreadCount > 0) {
                                    EtTextButton(
                                        text = if (state.markingAll) "Отмечаем…" else "Прочитать все",
                                        onClick = vm::markAllRead,
                                        enabled = !state.markingAll,
                                    )
                                }
                            },
                        )
                    }
                    if (state.notifications.isEmpty()) {
                        item(key = "notifications-empty") {
                            Text(
                                text = "Здесь появятся уведомления о диагностике ребёнка, решённых заданиях, ответах поддержки и привязке. Пока событий нет.",
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurfaceVariant,
                                modifier = Modifier.padding(horizontal = Space.x4),
                            )
                        }
                    } else {
                        items(state.notifications, key = { "notif:" + it.id }) { notification ->
                            NotificationCard(
                                notification = notification,
                                onClick = { vm.markRead(notification) },
                                modifier = Modifier.padding(horizontal = Space.x4),
                            )
                        }
                    }
                }
            }
        }
    }

    if (state.addDialogOpen) {
        AlertDialog(
            onDismissRequest = vm::closeAddDialog,
            shape = RoundedCornerShape(24.dp),
            containerColor = colors.surface,
            titleContentColor = colors.onSurface,
            textContentColor = colors.onSurfaceVariant,
            icon = { Icon(Icons.Rounded.PersonAdd, contentDescription = null, tint = colors.primary) },
            title = { Text("Добавить ребёнка", style = MaterialTheme.typography.titleLarge) },
            text = {
                Column {
                    Text(
                        text = "Укажи email, с которым ученик зарегистрирован в «ЭкзамТьюторе». Мы отправим ему заявку — доступ появится только после его подтверждения.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(10.dp))
                    ExamTextField(
                        value = state.email,
                        onValueChange = vm::onEmailChange,
                        label = "Email ученика",
                        placeholder = "student@example.com",
                        error = state.emailError,
                        enabled = !state.adding,
                        helper = "Ученик увидит заявку в профиле и на главной и сможет выбрать, делиться ли историей занятий.",
                    )
                    if (state.addError != null) {
                        Spacer(Modifier.height(8.dp))
                        AppInlineError(message = state.addError.orEmpty())
                    }
                }
            },
            confirmButton = {
                PrimaryButton(
                    text = "Отправить заявку",
                    onClick = vm::submitAdd,
                    loading = state.adding,
                    enabled = state.email.isNotBlank() && !state.adding,
                    modifier = Modifier.heightIn(min = 48.dp),
                )
            },
            dismissButton = {
                EtTextButton(text = "Отмена", onClick = vm::closeAddDialog, enabled = !state.adding)
            },
        )
    }
}

@Composable
private fun PendingRequestCard(
    link: FamilyLink,
    cancelling: Boolean,
    onCancel: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    ExamCard(modifier = modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusPill(text = "Ждёт подтверждения ученика", tone = StatusTone.ACCENT)
        }
        Spacer(Modifier.height(6.dp))
        Text(
            text = link.studentName.ifBlank { "Ученик" },
            style = MaterialTheme.typography.titleMedium,
            color = colors.onSurface,
        )
        if (link.studentEmail.isNotBlank()) {
            Text(text = link.studentEmail, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
        }
        Spacer(Modifier.height(4.dp))
        Text(
            text = "Ученик ещё не подтвердил привязку. Пока он не согласится, доступ к прогрессу и истории закрыт. " +
                if (link.shareHistory) "История занятий будет открыта, если ученик оставит переключатель включённым." else "История занятий будет закрыта.",
            style = MaterialTheme.typography.bodySmall,
            color = colors.onSurfaceVariant,
        )
        Spacer(Modifier.height(2.dp))
        EtTextButton(
            text = if (cancelling) "Отменяем…" else "Отменить заявку",
            onClick = onCancel,
            destructive = true,
            enabled = !cancelling,
        )
    }
}

@Composable
private fun ChildCard(
    child: FamilyChild,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    ExamCard(modifier = modifier.fillMaxWidth(), onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                modifier = Modifier.size(48.dp).clip(CircleShape).background(colors.primaryContainer),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = child.initials,
                    style = MaterialTheme.typography.titleLarge,
                    color = colors.onPrimaryContainer,
                    fontWeight = FontWeight.Bold,
                )
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = child.name.ifBlank { "Ученик" },
                        style = MaterialTheme.typography.titleMedium,
                        color = colors.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    if (child.unreadCount > 0) {
                        Spacer(Modifier.width(6.dp))
                        StatusPill(text = "Новых: ${child.unreadCount}", tone = StatusTone.ACCENT)
                    }
                }
                if (child.email.isNotBlank()) {
                    Text(text = child.email, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
                }
            }
            Icon(Icons.Rounded.ChevronRight, contentDescription = "Открыть кабинет ребёнка", tint = colors.muted, modifier = Modifier.size(22.dp))
        }
        Spacer(Modifier.height(10.dp))
        if (child.restricted) {
            NoticeBanner(
                text = "Ученик ограничил доступ к прогрессу. Ты можешь видеть только общие сведения; попроси его открыть доступ в разделе «Семья и доступ».",
                tone = NoticeTone.INFO,
            )
        } else {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(
                        text = child.readinessTitle,
                        style = MaterialTheme.typography.labelLarge,
                        color = colors.onSurface,
                    )
                    val parts = buildList {
                        child.tasksSolved?.let { add("решено заданий: $it") }
                        child.attemptsCount?.let { if (it > 0) add("попыток: $it") }
                        child.readinessPercent?.let { add("готовность: $it%") }
                    }
                    if (parts.isNotEmpty()) {
                        Text(
                            text = parts.joinToString(" · "),
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.onSurfaceVariant,
                        )
                    }
                }
                child.readinessPercent?.let { pct ->
                    Text(
                        text = "$pct%",
                        style = MaterialTheme.typography.titleLarge,
                        color = when (child.readinessLevel) {
                            "high" -> colors.success
                            "medium" -> colors.primary
                            "low" -> colors.accent
                            else -> colors.onSurface
                        },
                        fontWeight = FontWeight.Bold,
                    )
                }
            }
            child.readinessPercent?.let { pct ->
                Spacer(Modifier.height(6.dp))
                EtLinearProgress(
                    progress = (pct / 100f).coerceIn(0f, 1f),
                    color = when (child.readinessLevel) {
                        "high" -> colors.success
                        "medium" -> colors.primary
                        "low" -> colors.accent
                        else -> colors.primary
                    },
                    contentDescription = "Готовность ${child.readinessTitle}: $pct%",
                )
            }
            if (child.planProgressPercent != null) {
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "План: ${child.planProgressPercent}% · ${child.planNextTitle ?: "следующий шаг в кабинете"}",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (child.weakTopics.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                Text(text = "ЗОНЫ РОСТА", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                Spacer(Modifier.height(4.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    child.weakTopics.take(2).forEach { topic ->
                        PillTag(
                            text = topic.title,
                            containerColor = colors.accentContainer,
                            contentColor = colors.onAccentContainer,
                        )
                    }
                }
            }
            child.lastActivityAt?.let { at ->
                DateText.formatDateTime(at).takeIf { it.isNotBlank() }?.let {
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = "Последняя активность: $it" + (child.lastActivityTitle?.takeIf { t -> t.isNotBlank() }?.let { t -> " · $t" } ?: ""),
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
    }
}

@Composable
private fun NotificationCard(
    notification: AppNotification,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = ExamTheme.colors
    ExamCard(
        modifier = modifier.fillMaxWidth(),
        onClick = onClick,
        containerColor = if (notification.isRead) colors.surface else colors.primaryContainer.copy(alpha = 0.45f),
    ) {
        Row(verticalAlignment = Alignment.Top) {
            if (!notification.isRead) {
                Box(
                    modifier = Modifier.padding(top = 6.dp).size(8.dp).clip(CircleShape).background(colors.primary),
                )
                Spacer(Modifier.width(8.dp))
            }
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = notification.title.ifBlank { "Уведомление" },
                        style = MaterialTheme.typography.titleMedium,
                        color = colors.onSurface,
                        modifier = Modifier.weight(1f),
                    )
                    DateText.formatDateTime(notification.createdAt).takeIf { it.isNotBlank() }?.let {
                        Spacer(Modifier.width(6.dp))
                        Text(text = it, style = MaterialTheme.typography.labelSmall, color = colors.muted)
                    }
                }
                if (notification.body.isNotBlank()) {
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = notification.body,
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                }
                if (!notification.isRead) {
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = "Нажми, чтобы отметить прочитанным",
                        style = MaterialTheme.typography.labelSmall,
                        color = colors.primary,
                    )
                }
            }
        }
    }
}
