package ru.examtutor.feature.support

import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.CircularProgressIndicator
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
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
import ru.examtutor.core.design.EtIconButton
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AiReport
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.SupportAttachment
import ru.examtutor.domain.model.SupportLabels
import ru.examtutor.domain.model.SupportOption
import ru.examtutor.domain.model.TicketDetail
import ru.examtutor.domain.model.TicketMessage
import ru.examtutor.domain.repository.SupportRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.FullScreenLoading
import ru.examtutor.feature.components.StatusPill
import ru.examtutor.feature.components.StatusTone
import javax.inject.Inject

// ---- New ticket ----------------------------------------------------------------------------

data class NewTicketUiState(
    val category: String = "other",
    val subject: String = "",
    val message: String = "",
    val categories: List<SupportOption> = SupportLabels.ticketCategoryFallback,
    val subjectError: String? = null,
    val messageError: String? = null,
    val formError: AppError? = null,
    val submitting: Boolean = false,
    val attachment: SupportAttachment? = null,
    val uploading: Boolean = false,
    val attachmentError: String? = null,
    val maxAttachmentBytes: Long = 5L * 1024 * 1024,
    val taskId: String? = null,
    val sessionId: String? = null,
    val createdTicketId: String? = null,
)

@HiltViewModel
class NewTicketViewModel @Inject constructor(
    private val repository: SupportRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    private val _state = MutableStateFlow(
        NewTicketUiState(
            category = savedStateHandle.get<String>("category")?.takeIf { it.isNotBlank() } ?: "other",
            subject = savedStateHandle.get<String>("subject").orEmpty().take(160),
            taskId = savedStateHandle.get<String>("task_id")?.takeIf { it.isNotBlank() },
            sessionId = savedStateHandle.get<String>("session_id")?.takeIf { it.isNotBlank() },
        ),
    )
    val state: StateFlow<NewTicketUiState> = _state.asStateFlow()

    init {
        loadMeta()
    }

    private fun loadMeta() {
        viewModelScope.launch {
            when (val result = repository.meta()) {
                is AppResult.Success -> {
                    val categories = result.data.ticketCategories.ifEmpty { SupportLabels.ticketCategoryFallback }
                    _state.update {
                        it.copy(
                            categories = categories,
                            category = if (categories.any { c -> c.value == it.category }) it.category else categories.first().value,
                            maxAttachmentBytes = result.data.attachmentMaxBytes,
                        )
                    }
                }
                is AppResult.Failure -> Unit
            }
        }
    }

    fun onCategory(value: String) = _state.update { it.copy(category = value, formError = null) }
    fun onSubject(value: String) = _state.update { it.copy(subject = value.take(160), subjectError = null, formError = null) }
    fun onMessage(value: String) = _state.update { it.copy(message = value.take(4000), messageError = null, formError = null) }

    fun onAttachmentPicked(bytes: ByteArray, filename: String, mimeType: String) {
        if (_state.value.uploading) return
        if (bytes.size > _state.value.maxAttachmentBytes) {
            _state.update {
                it.copy(
                    attachmentError = "Файл больше ${_state.value.maxAttachmentBytes / (1024 * 1024)} МБ. Выбери файл поменьше или отправь обращение без вложения.",
                )
            }
            return
        }
        _state.update { it.copy(uploading = true, attachmentError = null, formError = null) }
        viewModelScope.launch {
            when (val result = repository.uploadAttachment(bytes, filename, mimeType)) {
                is AppResult.Success -> _state.update { it.copy(uploading = false, attachment = result.data, attachmentError = null) }
                is AppResult.Failure -> _state.update {
                    it.copy(
                        uploading = false,
                        attachmentError = "${result.error.userMessage} Можно отправить обращение без вложения.",
                    )
                }
            }
        }
    }

    fun onAttachmentReadFailed() {
        _state.update { it.copy(attachmentError = "Не удалось прочитать выбранный файл. Попробуй другой или отправь без вложения.") }
    }

    fun removeAttachment() = _state.update { it.copy(attachment = null, attachmentError = null) }

    fun submit() {
        val current = _state.value
        if (current.submitting || current.uploading) return
        val subject = current.subject.trim()
        val message = current.message.trim()
        val subjectError = when {
            subject.length < 3 -> "Тема должна быть не короче 3 символов."
            subject.length > 160 -> "Тема слишком длинная."
            else -> null
        }
        val messageError = when {
            message.length < 10 -> "Опиши ситуацию подробнее — минимум 10 символов."
            message.length > 4000 -> "Сообщение слишком длинное."
            else -> null
        }
        if (subjectError != null || messageError != null) {
            _state.update { it.copy(subjectError = subjectError, messageError = messageError, formError = null) }
            return
        }
        _state.update { it.copy(submitting = true, formError = null, subjectError = null, messageError = null) }
        viewModelScope.launch {
            when (
                val result = repository.createTicket(
                    category = current.category,
                    subject = subject,
                    message = message,
                    attachmentIds = listOfNotNull(current.attachment?.id?.takeIf { it.isNotBlank() }),
                    taskId = current.taskId,
                    tutorSessionId = current.sessionId,
                )
            ) {
                is AppResult.Success -> _state.update { it.copy(submitting = false, createdTicketId = result.data.id) }
                is AppResult.Failure -> _state.update { it.copy(submitting = false, formError = result.error) }
            }
        }
    }

    fun clearFormError() = _state.update { it.copy(formError = null) }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun NewTicketScreen(
    onBack: () -> Unit,
    onCreated: (String) -> Unit,
) {
    val vm: NewTicketViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    val context = LocalContext.current
    var navigated by remember { mutableStateOf(false) }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? ->
        if (uri != null) {
            val read = runCatching {
                val resolver = context.contentResolver
                val bytes = resolver.openInputStream(uri)?.use { it.readBytes() } ?: error("empty stream")
                var name = "screenshot.jpg"
                runCatching {
                    resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
                        if (cursor.moveToFirst()) {
                            val index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                            if (index >= 0) cursor.getString(index)?.takeIf { it.isNotBlank() }?.let { name = it }
                        }
                    }
                }
                val mime = resolver.getType(uri) ?: "image/jpeg"
                Triple(bytes, name, mime)
            }
            read.onSuccess { (bytes, name, mime) -> vm.onAttachmentPicked(bytes, name, mime) }
                .onFailure { vm.onAttachmentReadFailed() }
        }
    }

    LaunchedEffect(state.createdTicketId) {
        val id = state.createdTicketId
        if (id != null && !navigated) {
            navigated = true
            onCreated(id)
        }
    }

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        EtTopBar(
            title = "Новое обращение",
            subtitle = "Ответ придёт в «Мои обращения» и в уведомления",
            onBack = onBack,
        )
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
            verticalArrangement = Arrangement.spacedBy(Space.x3),
        ) {
            if (state.formError != null) {
                item(key = "form-error") {
                    AppInlineError(error = state.formError!!, onRetry = vm::clearFormError, retryLabel = "Скрыть")
                }
            }
            item(key = "form") {
                ExamCard(modifier = Modifier.fillMaxWidth()) {
                    Text(text = "ТЕМА ОБРАЩЕНИЯ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                    Spacer(Modifier.height(2.dp))
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                        state.categories.forEach { category ->
                            FilterPill(
                                text = category.label,
                                selected = state.category == category.value,
                                onClick = { vm.onCategory(category.value) },
                                enabled = !state.submitting,
                            )
                        }
                    }
                    Spacer(Modifier.height(6.dp))
                    ExamTextField(
                        value = state.subject,
                        onValueChange = vm::onSubject,
                        label = "Тема",
                        placeholder = "Коротко: что случилось?",
                        error = state.subjectError,
                        helper = "${state.subject.length}/160",
                        enabled = !state.submitting,
                    )
                    Spacer(Modifier.height(8.dp))
                    ExamTextField(
                        value = state.message,
                        onValueChange = vm::onMessage,
                        label = "Описание",
                        placeholder = "Что произошло, что уже пробовал(а), какой результат ожидал(а)?",
                        error = state.messageError,
                        helper = "${state.message.length}/4000",
                        enabled = !state.submitting,
                        singleLine = false,
                        maxLines = 8,
                        minLines = 5,
                    )
                    if (state.category == "ai_answer") {
                        Spacer(Modifier.height(8.dp))
                        NoticeBanner(
                            text = if (state.sessionId != null || state.taskId != null) {
                                "К обращению приложим ссылку на задание и сессию. Не указывай в тексте личные данные — только суть ошибки в ответе."
                            } else {
                                "Опиши, какой ответ тьютора кажется ошибочным и почему. Для жалобы из самого ответа тьютора используй кнопку «Сообщить об ошибке» в диалоге."
                            },
                            tone = NoticeTone.INFO,
                        )
                    }
                    Spacer(Modifier.height(10.dp))
                    Text(text = "ВЛОЖЕНИЕ (НЕОБЯЗАТЕЛЬНО)", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                    Spacer(Modifier.height(4.dp))
                    when {
                        state.uploading -> Row(verticalAlignment = Alignment.CenterVertically) {
                            CircularProgressIndicator(color = colors.primary, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(8.dp))
                            Text("Загружаем файл…", style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                        }
                        state.attachment != null -> Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.AttachFile, contentDescription = null, tint = colors.secondary, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text(
                                text = state.attachment!!.filename.ifBlank { "Файл" },
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurface,
                                modifier = Modifier.weight(1f),
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                            EtIconButton(
                                icon = Icons.Rounded.Close,
                                contentDescription = "Убрать вложение",
                                onClick = vm::removeAttachment,
                                enabled = !state.submitting,
                            )
                        }
                        else -> SecondaryButton(
                            text = "Прикрепить скриншот или файл",
                            onClick = { runCatching { picker.launch("*/*") }.onFailure { vm.onAttachmentReadFailed() } },
                            modifier = Modifier.fillMaxWidth(),
                            enabled = !state.submitting,
                            icon = Icons.Rounded.AttachFile,
                        )
                    }
                    if (state.attachmentError != null) {
                        Spacer(Modifier.height(6.dp))
                        NoticeBanner(text = state.attachmentError.orEmpty(), tone = NoticeTone.WARNING)
                    }
                    if (state.attachment == null && !state.uploading) {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "PNG, JPEG, WebP или PDF до 5 МБ. Файл загружается сразу при выборе.",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                        )
                    }
                    if (state.taskId != null || state.sessionId != null) {
                        Spacer(Modifier.height(8.dp))
                        Text(
                            text = "К обращению будет приложен контекст: " +
                                listOfNotNull(
                                    state.taskId?.let { "задание" },
                                    state.sessionId?.let { "сессия тьютора" },
                                ).joinToString(", ") + ".",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.onSurfaceVariant,
                        )
                    }
                }
            }
            item(key = "submit") {
                PrimaryButton(
                    text = "Отправить обращение",
                    onClick = vm::submit,
                    modifier = Modifier.fillMaxWidth(),
                    loading = state.submitting,
                    enabled = !state.uploading && state.subject.isNotBlank() && state.message.isNotBlank(),
                )
            }
            item(key = "privacy") {
                Text(
                    text = "Не прикладывай документы с паспортными данными, адресом и телефоном. Поддержке достаточно email аккаунта и описания проблемы.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.muted,
                )
            }
        }
    }
}

// ---- Ticket detail -------------------------------------------------------------------------

data class TicketDetailUiState(
    val loading: Boolean = true,
    val error: AppError? = null,
    val ticket: TicketDetail? = null,
    val replyText: String = "",
    val replySending: Boolean = false,
    val replyError: String? = null,
    val closing: Boolean = false,
    val actionError: String? = null,
)

@HiltViewModel
class TicketDetailViewModel @Inject constructor(
    private val repository: SupportRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    private val ticketId: String = savedStateHandle.get<String>("ticketId").orEmpty()
    private val _state = MutableStateFlow(TicketDetailUiState())
    val state: StateFlow<TicketDetailUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        if (ticketId.isBlank()) {
            _state.update { it.copy(loading = false, error = AppError.Unexpected("ticketId")) }
            return
        }
        _state.update { it.copy(loading = it.ticket == null, error = null, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.ticket(ticketId)) {
                is AppResult.Success -> _state.update { it.copy(loading = false, ticket = result.data, error = null) }
                is AppResult.Failure -> _state.update {
                    it.copy(loading = false, error = if (it.ticket == null) result.error else null, actionError = if (it.ticket == null) null else result.error.userMessage)
                }
            }
        }
    }

    fun onReplyChange(value: String) = _state.update { it.copy(replyText = value.take(4000), replyError = null, actionError = null) }

    fun sendReply() {
        val current = _state.value
        val ticket = current.ticket ?: return
        if (current.replySending || current.closing) return
        if (ticket.isClosed) {
            _state.update { it.copy(replyError = "Обращение закрыто. Создай новое, если вопрос остался.") }
            return
        }
        val text = current.replyText.trim()
        if (text.isEmpty()) {
            _state.update { it.copy(replyError = "Введи сообщение для поддержки.") }
            return
        }
        _state.update { it.copy(replySending = true, replyError = null, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.replyTicket(ticket.id, text)) {
                is AppResult.Success -> {
                    _state.update { it.copy(replySending = false, replyText = "") }
                    reloadTicket()
                }
                is AppResult.Failure -> _state.update { it.copy(replySending = false, replyError = result.error.userMessage) }
            }
        }
    }

    fun closeTicket() {
        val current = _state.value
        val ticket = current.ticket ?: return
        if (current.closing || current.replySending || ticket.isClosed) return
        _state.update { it.copy(closing = true, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.closeTicket(ticket.id)) {
                is AppResult.Success -> {
                    _state.update { it.copy(closing = false) }
                    reloadTicket()
                }
                is AppResult.Failure -> _state.update { it.copy(closing = false, actionError = result.error.userMessage) }
            }
        }
    }

    private suspend fun reloadTicket() {
        when (val refreshed = repository.ticket(ticketId)) {
            is AppResult.Success -> _state.update { it.copy(ticket = refreshed.data, error = null) }
            is AppResult.Failure -> _state.update { it.copy(actionError = "Сообщение отправлено, но не удалось обновить обращение: ${refreshed.error.userMessage}") }
        }
    }

    fun clearActionError() = _state.update { it.copy(actionError = null) }
}

@Composable
fun TicketDetailScreen(onBack: () -> Unit) {
    val vm: TicketDetailViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    val ticket = state.ticket
    var showCloseDialog by remember { mutableStateOf(false) }

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        EtTopBar(
            title = ticket?.ticketNumber?.ifBlank { "Обращение" } ?: "Обращение",
            subtitle = ticket?.subject?.takeIf { it.isNotBlank() },
            onBack = onBack,
            actions = {
                EtIconButton(
                    icon = Icons.Rounded.Refresh,
                    contentDescription = "Обновить обращение",
                    onClick = vm::load,
                    enabled = !state.loading && !state.replySending && !state.closing,
                )
            },
        )
        when {
            state.loading && ticket == null -> FullScreenLoading(label = "Открываем обращение…")
            state.error != null && ticket == null -> AppErrorView(
                error = state.error!!,
                onRetry = vm::load,
                title = "Не удалось открыть обращение",
                secondaryLabel = "Назад",
                onSecondary = onBack,
                modifier = Modifier.fillMaxSize(),
            )
            ticket != null -> TicketDetailContent(
                ticket = ticket,
                state = state,
                vm = vm,
                onRequestClose = { showCloseDialog = true },
            )
        }
    }

    if (showCloseDialog && ticket != null) {
        EtDialog(
            title = "Закрыть обращение?",
            message = "После закрытия писать в это обращение будет нельзя. Если вопрос останется, создай новое обращение — мы увидим историю.",
            confirmLabel = "Закрыть обращение",
            dismissLabel = "Отмена",
            onConfirm = {
                showCloseDialog = false
                vm.closeTicket()
            },
            onDismiss = { showCloseDialog = false },
            loading = state.closing,
            icon = Icons.Rounded.Close,
        )
    }
}

@Composable
private fun TicketDetailContent(
    ticket: TicketDetail,
    state: TicketDetailUiState,
    vm: TicketDetailViewModel,
    onRequestClose: () -> Unit,
) {
    val colors = ExamTheme.colors
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
        verticalArrangement = Arrangement.spacedBy(Space.x3),
    ) {
        item(key = "header") {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    StatusPill(text = ticket.statusLabel, tone = ticketStatusTone(ticket.status))
                    Spacer(Modifier.width(6.dp))
                    StatusPill(text = ticket.categoryLabel, tone = StatusTone.NEUTRAL)
                }
                Spacer(Modifier.height(8.dp))
                Text(
                    text = ticket.subject.ifBlank { ticket.categoryLabel },
                    style = MaterialTheme.typography.titleLarge,
                    color = colors.onSurface,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = listOfNotNull(
                        DateText.formatDateTime(ticket.createdAt).takeIf { it.isNotBlank() }?.let { "создано $it" },
                        "${ticket.messagesCount} сообщений",
                        if (ticket.isClosed) ticket.closedAt?.let { DateText.formatDateTime(it).takeIf { t -> t.isNotBlank() }?.let { d -> "закрыто $d" } } else null,
                    ).joinToString(" · "),
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.muted,
                )
                if (ticket.aiReport != null) {
                    Spacer(Modifier.height(10.dp))
                    AiReportContextCard(ticket.aiReport!!)
                }
            }
        }
        if (state.actionError != null) {
            item(key = "action-error") {
                AppInlineError(message = state.actionError, onRetry = vm::clearActionError, retryLabel = "Скрыть")
            }
        }
        if (ticket.messages.isEmpty()) {
            item(key = "no-messages") {
                Text(
                    text = "Сообщений пока нет. Ожидай ответ поддержки — он появится здесь и в уведомлениях.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                )
            }
        } else {
            items(ticket.messages, key = { it.id.ifBlank { it.hashCode().toString() } }) { message ->
                TicketMessageCard(message)
            }
        }
        if (ticket.isClosed) {
            item(key = "closed") {
                NoticeBanner(
                    text = "Обращение закрыто. Если вопрос остался — создай новое обращение, мы увидим предыдущую переписку.",
                    tone = NoticeTone.INFO,
                )
            }
        } else {
            item(key = "reply") {
                ExamCard(modifier = Modifier.fillMaxWidth()) {
                    Text(text = "ОТВЕТИТЬ В ОБРАЩЕНИЕ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                    Spacer(Modifier.height(6.dp))
                    ExamTextField(
                        value = state.replyText,
                        onValueChange = vm::onReplyChange,
                        placeholder = "Напиши ответ или уточнение…",
                        enabled = !state.replySending && !state.closing,
                        singleLine = false,
                        maxLines = 6,
                        minLines = 3,
                        helper = "${state.replyText.length}/4000",
                        error = state.replyError,
                    )
                    Spacer(Modifier.height(8.dp))
                    PrimaryButton(
                        text = "Отправить ответ",
                        onClick = vm::sendReply,
                        modifier = Modifier.fillMaxWidth(),
                        loading = state.replySending,
                        enabled = state.replyText.isNotBlank() && !state.closing,
                    )
                    Spacer(Modifier.height(4.dp))
                    SecondaryButton(
                        text = "Закрыть обращение",
                        onClick = onRequestClose,
                        modifier = Modifier.fillMaxWidth(),
                        enabled = !state.replySending && !state.closing,
                        icon = Icons.Rounded.Close,
                    )
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = "Поддержка отвечает в рабочие часы. Ответ придёт в это обращение и в уведомления.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                }
            }
        }
    }
}

@Composable
private fun TicketMessageCard(message: TicketMessage) {
    val colors = ExamTheme.colors
    val admin = message.isAdmin
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(18.dp),
        color = if (admin) colors.surface else colors.primaryContainer,
        border = androidx.compose.foundation.BorderStroke(1.dp, if (admin) colors.outlineVariant else colors.primaryContainer),
    ) {
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = if (admin) "ПОДДЕРЖКА" else "ТЫ",
                    style = MaterialTheme.typography.labelSmall,
                    color = if (admin) colors.muted else colors.onPrimaryContainer,
                    modifier = Modifier.weight(1f),
                )
                val whenText = DateText.formatDateTime(message.createdAt)
                if (whenText.isNotBlank()) {
                    Text(text = whenText, style = MaterialTheme.typography.labelSmall, color = colors.muted)
                }
            }
            Spacer(Modifier.height(6.dp))
            Text(
                text = message.body,
                style = MaterialTheme.typography.bodyLarge,
                color = if (admin) colors.onSurface else colors.onPrimaryContainer,
            )
            if (message.attachments.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                message.attachments.forEach { attachment ->
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 2.dp)) {
                        Icon(Icons.Rounded.AttachFile, contentDescription = null, tint = colors.onSurfaceVariant, modifier = Modifier.size(15.dp))
                        Spacer(Modifier.width(5.dp))
                        Text(
                            text = attachment.filename.ifBlank { "Вложение" },
                            style = MaterialTheme.typography.labelMedium,
                            color = colors.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun AiReportContextCard(report: AiReport) {
    val colors = ExamTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(14.dp),
        color = colors.surfaceVariant,
        border = androidx.compose.foundation.BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = "ЖАЛОБА НА ОТВЕТ ИИ",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                    modifier = Modifier.weight(1f),
                )
                StatusPill(text = report.statusLabel, tone = StatusTone.NEUTRAL)
            }
            if (!report.description.isNullOrBlank()) {
                Spacer(Modifier.height(6.dp))
                Text(text = "Описание: ${report.description}", style = MaterialTheme.typography.bodySmall, color = colors.onSurface)
            }
            if (report.messageText.isNotBlank()) {
                Spacer(Modifier.height(6.dp))
                Text(text = "Ответ тьютора", style = MaterialTheme.typography.labelMedium, color = colors.onSurfaceVariant)
                Spacer(Modifier.height(2.dp))
                Text(
                    text = report.messageText,
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurface,
                    maxLines = 8,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (report.sources.isNotEmpty()) {
                Spacer(Modifier.height(6.dp))
                Text(text = "Источники: ${report.sources.joinToString("; ")}", style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
            }
            val meta = buildList {
                report.model?.takeIf { it.isNotBlank() }?.let { add("модель: $it") }
                report.promptVersion?.takeIf { it.isNotBlank() }?.let { add("промпт: $it") }
                report.messageCreatedAt?.let { DateText.formatDateTime(it).takeIf { t -> t.isNotBlank() } }?.let { add("время: $it") }
            }
            if (meta.isNotEmpty()) {
                Spacer(Modifier.height(4.dp))
                Text(text = meta.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = colors.muted)
            }
        }
    }
}
