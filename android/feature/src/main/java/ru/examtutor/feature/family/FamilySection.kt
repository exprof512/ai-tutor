package ru.examtutor.feature.family

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.FamilyRestroom
import androidx.compose.material.icons.rounded.LinkOff
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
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
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SkeletonBlock
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.FamilyLink
import ru.examtutor.domain.repository.FamilyRepository
import ru.examtutor.feature.components.AppInlineError
import javax.inject.Inject

data class FamilyUiState(
    val loading: Boolean = false,
    val loaded: Boolean = false,
    val error: AppError? = null,
    val links: List<FamilyLink> = emptyList(),
    val shareDraft: Map<String, Boolean> = emptyMap(),
    val busyIds: Set<String> = emptySet(),
    val actionError: String? = null,
) {
    val myRole: String get() = links.firstOrNull { it.myRole.isNotBlank() }?.myRole ?: "student"
    val isParent: Boolean get() = myRole == "parent"
    val pendingForMe: List<FamilyLink>
        get() = links.filter {
            it.isPending && (it.direction == "incoming" || (it.direction.isBlank() && it.myRole != "parent"))
        }
    val pendingOutgoing: List<FamilyLink>
        get() = links.filter { it.isPending && (it.direction == "outgoing" || (it.direction.isBlank() && it.myRole == "parent")) }
    val active: List<FamilyLink> get() = links.filter { it.isActive }
    val incomingRequestCount: Int get() = pendingForMe.size
}

@HiltViewModel
class FamilyViewModel @Inject constructor(
    private val repository: FamilyRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(FamilyUiState())
    val state: StateFlow<FamilyUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load(force: Boolean = false) {
        val current = _state.value
        if (!force && (current.loading || current.loaded)) return
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            when (val result = repository.links()) {
                is AppResult.Success -> _state.update { state ->
                    val draft = result.data.filter { it.isPending }.associate { it.id to it.shareHistory }
                    state.copy(
                        loading = false,
                        loaded = true,
                        error = null,
                        links = result.data,
                        shareDraft = state.shareDraft + draft,
                    )
                }
                is AppResult.Failure -> _state.update {
                    it.copy(loading = false, loaded = true, error = result.error)
                }
            }
        }
    }

    fun setPendingShare(linkId: String, value: Boolean) {
        _state.update { it.copy(shareDraft = it.shareDraft + (linkId to value), actionError = null) }
    }

    fun respond(link: FamilyLink, accept: Boolean) {
        if (link.id in _state.value.busyIds) return
        _state.update { it.copy(busyIds = it.busyIds + link.id, actionError = null) }
        val share = _state.value.shareDraft[link.id] ?: link.shareHistory
        viewModelScope.launch {
            when (val result = repository.respond(link.id, accept, share)) {
                is AppResult.Success -> {
                    _state.update { state ->
                        state.copy(
                            busyIds = state.busyIds - link.id,
                            links = state.links.map { if (it.id == link.id) result.data else it },
                            shareDraft = state.shareDraft + (link.id to result.data.shareHistory),
                        )
                    }
                    load(force = true)
                }
                is AppResult.Failure -> _state.update {
                    it.copy(busyIds = it.busyIds - link.id, actionError = result.error.userMessage)
                }
            }
        }
    }

    fun setShare(link: FamilyLink, share: Boolean) {
        if (link.id in _state.value.busyIds) return
        _state.update { state ->
            state.copy(
                busyIds = state.busyIds + link.id,
                actionError = null,
                links = state.links.map {
                    if (it.id == link.id) {
                        it.copy(shareHistory = share, permissions = it.permissions.copy(viewTutorHistory = share))
                    } else it
                },
            )
        }
        viewModelScope.launch {
            when (val result = repository.updatePermissions(link.id, share)) {
                is AppResult.Success -> _state.update { state ->
                    state.copy(
                        busyIds = state.busyIds - link.id,
                        links = state.links.map { if (it.id == link.id) result.data else it },
                        shareDraft = state.shareDraft + (link.id to result.data.shareHistory),
                    )
                }
                is AppResult.Failure -> {
                    _state.update { state ->
                        state.copy(
                            busyIds = state.busyIds - link.id,
                            actionError = result.error.userMessage,
                            links = state.links.map {
                                if (it.id == link.id) {
                                    it.copy(shareHistory = !share, permissions = it.permissions.copy(viewTutorHistory = !share))
                                } else it
                            },
                        )
                    }
                }
            }
        }
    }

    fun revoke(link: FamilyLink) {
        if (link.id in _state.value.busyIds) return
        _state.update { it.copy(busyIds = it.busyIds + link.id, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.revoke(link.id)) {
                is AppResult.Success -> {
                    _state.update { state ->
                        state.copy(
                            busyIds = state.busyIds - link.id,
                            links = state.links.map {
                                if (it.id == link.id) it.copy(status = "revoked") else it
                            },
                        )
                    }
                    load(force = true)
                }
                is AppResult.Failure -> _state.update {
                    it.copy(busyIds = it.busyIds - link.id, actionError = result.error.userMessage)
                }
            }
        }
    }

    fun clearActionError() = _state.update { it.copy(actionError = null) }
}

/**
 * Student-facing transparency block (also works for the parent profile): incoming parent
 * requests with an explicit consent switch, active links, history sharing and revocation.
 */
@Composable
fun FamilySection(
    modifier: Modifier = Modifier,
    onOpenSupport: (() -> Unit)? = null,
) {
    val vm: FamilyViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var revokeTarget by remember { mutableStateOf<FamilyLink?>(null) }

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.load(force = true) }

    Column(modifier = modifier.fillMaxWidth()) {
        when {
            state.loading && !state.loaded && state.links.isEmpty() -> {
                ExamCard(modifier = Modifier.fillMaxWidth()) {
                    Text(
                        text = "СЕМЬЯ И ДОСТУП",
                        style = MaterialTheme.typography.labelSmall,
                        color = colors.muted,
                    )
                    Spacer(Modifier.height(10.dp))
                    SkeletonBlock(Modifier.fillMaxWidth(0.7f).height(18.dp))
                    Spacer(Modifier.height(8.dp))
                    SkeletonBlock(Modifier.fillMaxWidth().height(14.dp))
                }
            }
            state.error != null && state.links.isEmpty() -> {
                if ((state.error as? AppError.Api)?.httpStatus != 404) {
                    AppInlineError(
                        message = "Не удалось загрузить семейные привязки: ${state.error!!.userMessage}",
                        onRetry = { vm.load(force = true) },
                        retryLabel = "Повторить",
                    )
                }
            }
            else -> {
                ExamCard(modifier = Modifier.fillMaxWidth()) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            imageVector = Icons.Rounded.FamilyRestroom,
                            contentDescription = null,
                            tint = colors.primary,
                            modifier = Modifier.size(22.dp),
                        )
                        Spacer(Modifier.width(8.dp))
                        Text(
                            text = "СЕМЬЯ И ДОСТУП",
                            style = MaterialTheme.typography.labelSmall,
                            color = colors.muted,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    Spacer(Modifier.height(6.dp))
                    if (state.actionError != null) {
                        AppInlineError(
                            message = state.actionError.orEmpty(),
                            onRetry = vm::clearActionError,
                            retryLabel = "Скрыть",
                        )
                        Spacer(Modifier.height(8.dp))
                    }
                    if (!state.isParent) {
                        StudentFamilyContent(state, vm, onRequestRevoke = { revokeTarget = it })
                    } else {
                        ParentFamilyContent(state, vm, onRequestRevoke = { revokeTarget = it }, onOpenSupport = onOpenSupport)
                    }
                }
            }
        }
    }

    revokeTarget?.let { link ->
        val isParentLink = state.isParent
        EtDialog(
            title = if (isParentLink) "Отозвать привязку?" else "Отозвать доступ родителя?",
            message = if (isParentLink) {
                "Доступ к данным ученика будет закрыт сразу. Ученик увидит, что привязка отозвана. Повторно отправить заявку можно будет позже."
            } else {
                "Доступ родителя к твоему прогрессу и истории будет закрыт сразу. Родитель увидит, что привязка отозвана. Ты сможешь подтвердить новую заявку позже."
            },
            confirmLabel = "Отозвать доступ",
            dismissLabel = "Отмена",
            onConfirm = {
                revokeTarget = null
                vm.revoke(link)
            },
            onDismiss = { revokeTarget = null },
            destructive = true,
            loading = link.id in state.busyIds,
            icon = Icons.Rounded.LinkOff,
        )
    }
}

@Composable
private fun StudentFamilyContent(
    state: FamilyUiState,
    vm: FamilyViewModel,
    onRequestRevoke: (FamilyLink) -> Unit,
) {
    val colors = ExamTheme.colors
    val pending = state.pendingForMe
    val active = state.active
    if (pending.isEmpty() && active.isEmpty()) {
        Text(
            text = "Родитель сможет видеть твой прогресс только после того, как ты подтвердишь привязку. Пока заявок нет. Когда родитель отправит заявку по твоему email, она появится здесь — ты сможешь принять её или отклонить.",
            style = MaterialTheme.typography.bodyMedium,
            color = colors.onSurfaceVariant,
        )
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.Top) {
            Icon(Icons.Rounded.Lock, contentDescription = null, tint = colors.muted, modifier = Modifier.size(15.dp).padding(top = 2.dp))
            Spacer(Modifier.width(6.dp))
            Text(
                text = "Ты сам(а) решаешь, делиться ли историей занятий, и можешь отозвать доступ в любой момент.",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
    }
    if (pending.isNotEmpty()) {
        Text(
            text = "ЗАЯВКИ РОДИТЕЛЕЙ",
            style = MaterialTheme.typography.labelSmall,
            color = colors.muted,
        )
        pending.forEach { link ->
            Spacer(Modifier.height(8.dp))
            val busy = link.id in state.busyIds
            val share = state.shareDraft[link.id] ?: link.shareHistory
            NoticeBanner(
                text = "${link.parentName.ifBlank { "Родитель" }} (${link.parentEmail}) хочет видеть твой прогресс и историю занятий.",
                tone = NoticeTone.INFO,
            )
            Spacer(Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(
                        text = "Делиться историей занятий",
                        style = MaterialTheme.typography.bodyLarge,
                        color = colors.onSurface,
                    )
                    Text(
                        text = if (share) {
                            "Родитель увидит диалоги с тьютором, попытки, подсказки и источники. Прогресс, диагностика и план — по разрешениям."
                        } else {
                            "История занятий будет закрыта: родитель не увидит диалоги и детали. Остальной прогресс — по разрешениям."
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.onSurfaceVariant,
                    )
                }
                Spacer(Modifier.width(8.dp))
                Switch(
                    checked = share,
                    onCheckedChange = { vm.setPendingShare(link.id, it) },
                    enabled = !busy,
                )
            }
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                PrimaryButton(
                    text = "Принять",
                    onClick = { vm.respond(link, accept = true) },
                    modifier = Modifier.weight(1f),
                    enabled = !busy,
                    loading = busy,
                )
                SecondaryButton(
                    text = "Отклонить",
                    onClick = { vm.respond(link, accept = false) },
                    modifier = Modifier.weight(1f),
                    enabled = !busy,
                )
            }
            if (pending.lastOrNull()?.id != link.id) {
                Spacer(Modifier.height(12.dp))
            }
        }
        if (active.isNotEmpty()) Spacer(Modifier.height(14.dp))
    }
    if (active.isNotEmpty()) {
        Text(
            text = "ПОДКЛЮЧЁННЫЕ РОДИТЕЛИ",
            style = MaterialTheme.typography.labelSmall,
            color = colors.muted,
        )
        active.forEach { link ->
            Spacer(Modifier.height(10.dp))
            val busy = link.id in state.busyIds
            Column(Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = link.parentName.ifBlank { "Родитель" },
                            style = MaterialTheme.typography.titleMedium,
                            color = colors.onSurface,
                        )
                        if (link.parentEmail.isNotBlank()) {
                            Text(
                                text = link.parentEmail,
                                style = MaterialTheme.typography.bodySmall,
                                color = colors.onSurfaceVariant,
                            )
                        }
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "История",
                            style = MaterialTheme.typography.labelMedium,
                            color = colors.onSurfaceVariant,
                        )
                        Spacer(Modifier.width(6.dp))
                        Switch(
                            checked = link.shareHistory && link.permissions.viewTutorHistory,
                            onCheckedChange = { vm.setShare(link, it) },
                            enabled = !busy,
                        )
                    }
                }
                Spacer(Modifier.height(4.dp))
                Text(
                    text = if (link.shareHistory && link.permissions.viewTutorHistory) {
                        "История занятий открыта. Родитель видит диалоги, попытки и источники."
                    } else {
                        "История занятий закрыта. Родитель не видит диалоги; остальные разделы — по разрешениям."
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(4.dp))
                EtTextButton(
                    text = "Отозвать доступ",
                    onClick = { onRequestRevoke(link) },
                    destructive = true,
                    enabled = !busy,
                    icon = Icons.Rounded.LinkOff,
                )
            }
            if (active.lastOrNull()?.id != link.id) {
                Spacer(Modifier.height(8.dp))
            }
        }
        Spacer(Modifier.height(8.dp))
        Text(
            text = "Отзыв доступа действует сразу. Родитель не сможет открыть твои данные, пока ты не подтвердишь новую заявку.",
            style = MaterialTheme.typography.bodySmall,
            color = colors.muted,
        )
    }
}

@Composable
private fun ParentFamilyContent(
    state: FamilyUiState,
    vm: FamilyViewModel,
    onRequestRevoke: (FamilyLink) -> Unit,
    onOpenSupport: (() -> Unit)?,
) {
    val colors = ExamTheme.colors
    val active = state.active
    val pending = state.pendingOutgoing
    if (pending.isNotEmpty()) {
        Text(text = "ОТПРАВЛЕННЫЕ ЗАЯВКИ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
        pending.forEach { link ->
            Spacer(Modifier.height(6.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(
                        text = link.studentName.ifBlank { "Ученик" },
                        style = MaterialTheme.typography.bodyLarge,
                        color = colors.onSurface,
                    )
                    Text(
                        text = "${link.studentEmail} · ждёт подтверждения ученика",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.onSurfaceVariant,
                    )
                }
                val busy = link.id in state.busyIds
                EtTextButton(
                    text = "Отменить заявку",
                    onClick = { onRequestRevoke(link) },
                    destructive = true,
                    enabled = !busy,
                )
            }
        }
        if (active.isNotEmpty()) Spacer(Modifier.height(10.dp))
    }
    if (active.isNotEmpty()) {
        Text(text = "ПОДКЛЮЧЁННЫЕ ДЕТИ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
        active.forEach { link ->
            Spacer(Modifier.height(8.dp))
            val busy = link.id in state.busyIds
            Column(Modifier.fillMaxWidth()) {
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
                    text = if (link.shareHistory && link.permissions.viewTutorHistory) {
                        "История занятий открыта учеником."
                    } else {
                        "Ученик закрыл историю занятий — диалоги и детали недоступны."
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(4.dp))
                EtTextButton(
                    text = "Отозвать привязку",
                    onClick = { onRequestRevoke(link) },
                    destructive = true,
                    enabled = !busy,
                    icon = Icons.Rounded.LinkOff,
                )
            }
        }
        Spacer(Modifier.height(8.dp))
    }
    if (active.isEmpty() && pending.isEmpty()) {
        Text(
            text = "Пока нет привязанных детей. Добавь ребёнка по email в разделе «Дети» — после его подтверждения здесь появится привязка.",
            style = MaterialTheme.typography.bodyMedium,
            color = colors.onSurfaceVariant,
        )
        Spacer(Modifier.height(6.dp))
    }
    Row(verticalAlignment = Alignment.Top) {
        Icon(Icons.Rounded.Lock, contentDescription = null, tint = colors.muted, modifier = Modifier.size(15.dp).padding(top = 2.dp))
        Spacer(Modifier.width(6.dp))
        Text(
            text = "Разрешения и уведомления настраивает ученик. Родитель может только отозвать привязку. " +
                (if (onOpenSupport != null) "Вопросы — через поддержку." else ""),
            style = MaterialTheme.typography.bodySmall,
            color = colors.muted,
        )
    }
    if (onOpenSupport != null) {
        Spacer(Modifier.height(2.dp))
        EtTextButton(text = "Написать в поддержку", onClick = onOpenSupport)
    }
}

/** Prominent Home banner for a student who has incoming parent link requests. */
@Composable
fun PendingFamilyBanner(
    onOpenProfile: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val vm: FamilyViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    if (state.pendingForMe.isEmpty()) return
    val first = state.pendingForMe.first()
    NoticeBanner(
        text = if (state.pendingForMe.size == 1) {
            "${first.parentName.ifBlank { "Родитель" }} хочет видеть твой прогресс. Подтверди привязку или отклони её в профиле."
        } else {
            "У тебя ${state.pendingForMe.size} заявки от родителей. Подтверди привязку или отклони её в профиле."
        },
        tone = NoticeTone.INFO,
        actionLabel = "Открыть",
        onAction = onOpenProfile,
        modifier = modifier,
    )
}
