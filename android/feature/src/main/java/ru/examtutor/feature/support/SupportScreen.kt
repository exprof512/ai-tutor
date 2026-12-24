package ru.examtutor.feature.support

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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.SupportAgent
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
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
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.FeedbackItem
import ru.examtutor.domain.model.ReviewItem
import ru.examtutor.domain.model.SupportLabels
import ru.examtutor.domain.model.SupportMeta
import ru.examtutor.domain.model.SupportOption
import ru.examtutor.domain.model.TicketListItem
import ru.examtutor.domain.repository.SupportRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.FullScreenLoading
import ru.examtutor.feature.components.RatingStars
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.components.StatusPill
import ru.examtutor.feature.components.StatusTone
import javax.inject.Inject

enum class SupportTab(val label: String) {
    TICKETS("Мои обращения"),
    REVIEWS("Мои отзывы"),
    FEEDBACK("Идея"),
}

data class SupportUiState(
    val loading: Boolean = true,
    val error: AppError? = null,
    val tickets: List<TicketListItem> = emptyList(),
    val reviews: List<ReviewItem> = emptyList(),
    val feedback: List<FeedbackItem> = emptyList(),
    val meta: SupportMeta = SupportMeta(
        ticketCategories = SupportLabels.ticketCategoryFallback,
        feedbackCategories = SupportLabels.feedbackCategoryFallback,
    ),
    val tab: SupportTab = SupportTab.TICKETS,
    val reviewRating: Int = 0,
    val reviewText: String = "",
    val reviewSaving: Boolean = false,
    val reviewError: String? = null,
    val reviewSuccess: String? = null,
    val deletingReviewIds: Set<String> = emptySet(),
    val feedbackCategory: String = "suggestion",
    val feedbackMessage: String = "",
    val feedbackSaving: Boolean = false,
    val feedbackError: String? = null,
    val feedbackSuccess: String? = null,
    val actionError: String? = null,
)

@HiltViewModel
class SupportViewModel @Inject constructor(
    private val repository: SupportRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(SupportUiState())
    val state: StateFlow<SupportUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        _state.update { it.copy(loading = it.tickets.isEmpty() && it.reviews.isEmpty() && it.feedback.isEmpty(), error = null) }
        viewModelScope.launch {
            val tickets = repository.tickets()
            val reviews = repository.reviewsMine()
            val feedback = repository.feedbackMine()
            val meta = repository.meta()
            when (tickets) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        loading = false,
                        error = null,
                        tickets = tickets.data,
                        reviews = (reviews as? AppResult.Success)?.data ?: it.reviews,
                        feedback = (feedback as? AppResult.Success)?.data ?: it.feedback,
                        meta = (meta as? AppResult.Success)?.data ?: it.meta,
                    )
                }
                is AppResult.Failure -> _state.update {
                    it.copy(loading = false, error = tickets.error)
                }
            }
        }
    }

    fun setTab(tab: SupportTab) = _state.update { it.copy(tab = tab, actionError = null) }

    // ---- Reviews ----
    fun onReviewRating(value: Int) = _state.update { it.copy(reviewRating = value.coerceIn(1, 5), reviewError = null, reviewSuccess = null) }
    fun onReviewText(value: String) = _state.update { it.copy(reviewText = value.take(2000), reviewError = null, reviewSuccess = null) }

    fun submitReview() {
        val current = _state.value
        if (current.reviewSaving) return
        if (current.reviewRating !in 1..5) {
            _state.update { it.copy(reviewError = "Выбери оценку от 1 до 5 звёзд.") }
            return
        }
        _state.update { it.copy(reviewSaving = true, reviewError = null, reviewSuccess = null) }
        viewModelScope.launch {
            when (val result = repository.createReview(current.reviewRating, current.reviewText.trim().takeIf { it.isNotEmpty() })) {
                is AppResult.Success -> {
                    val refreshed = repository.reviewsMine()
                    _state.update {
                        it.copy(
                            reviewSaving = false,
                            reviewRating = 0,
                            reviewText = "",
                            reviewSuccess = "Спасибо! Отзыв опубликован.",
                            reviews = (refreshed as? AppResult.Success)?.data ?: (listOf(result.data) + it.reviews),
                            error = null,
                        )
                    }
                }
                is AppResult.Failure -> _state.update { it.copy(reviewSaving = false, reviewError = result.error.userMessage) }
            }
        }
    }

    fun deleteReview(id: String) {
        if (id in _state.value.deletingReviewIds) return
        _state.update { it.copy(deletingReviewIds = it.deletingReviewIds + id, actionError = null) }
        viewModelScope.launch {
            when (val result = repository.deleteReview(id)) {
                is AppResult.Success -> _state.update {
                    it.copy(
                        deletingReviewIds = it.deletingReviewIds - id,
                        reviews = it.reviews.filterNot { r -> r.id == id },
                    )
                }
                is AppResult.Failure -> _state.update {
                    it.copy(deletingReviewIds = it.deletingReviewIds - id, actionError = result.error.userMessage)
                }
            }
        }
    }

    // ---- Feedback ----
    fun onFeedbackCategory(value: String) = _state.update { it.copy(feedbackCategory = value, feedbackError = null, feedbackSuccess = null) }
    fun onFeedbackMessage(value: String) = _state.update { it.copy(feedbackMessage = value.take(4000), feedbackError = null, feedbackSuccess = null) }

    fun submitFeedback() {
        val current = _state.value
        if (current.feedbackSaving) return
        val message = current.feedbackMessage.trim()
        if (message.length < 5) {
            _state.update { it.copy(feedbackError = "Опиши идею или проблему — минимум 5 символов.") }
            return
        }
        _state.update { it.copy(feedbackSaving = true, feedbackError = null, feedbackSuccess = null) }
        viewModelScope.launch {
            when (val result = repository.createFeedback(current.feedbackCategory, message)) {
                is AppResult.Success -> {
                    val refreshed = repository.feedbackMine()
                    _state.update {
                        it.copy(
                            feedbackSaving = false,
                            feedbackMessage = "",
                            feedbackSuccess = "Спасибо! Сообщение отправлено команде.",
                            feedback = (refreshed as? AppResult.Success)?.data ?: (listOf(result.data) + it.feedback),
                        )
                    }
                }
                is AppResult.Failure -> _state.update { it.copy(feedbackSaving = false, feedbackError = result.error.userMessage) }
            }
        }
    }

    fun clearActionError() = _state.update { it.copy(actionError = null) }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SupportScreen(
    onOpenTicket: (String) -> Unit,
    onNewTicket: () -> Unit,
    onBack: (() -> Unit)? = null,
    embedded: Boolean = false,
) {
    val vm: SupportViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var pendingDelete by remember { mutableStateOf<ReviewItem?>(null) }

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        if (embedded || onBack == null) {
            ScreenHeader(
                title = "Поддержка",
                subtitle = "Обращения, отзывы и идеи — мы читаем каждое сообщение.",
            )
        } else {
            EtTopBar(
                title = "Обратная связь",
                subtitle = "Обращения, отзывы и идеи",
                onBack = onBack,
                actions = {
                    EtIconButton(
                        icon = Icons.Rounded.Refresh,
                        contentDescription = "Обновить",
                        onClick = vm::load,
                        enabled = !state.loading,
                    )
                },
            )
        }
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
            verticalArrangement = Arrangement.spacedBy(Space.x3),
        ) {
            item(key = "tabs") {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(Space.x2),
                    verticalArrangement = Arrangement.spacedBy(0.dp),
                ) {
                    SupportTab.entries.forEach { tab ->
                        val count = when (tab) {
                            SupportTab.TICKETS -> state.tickets.size
                            SupportTab.REVIEWS -> state.reviews.size
                            SupportTab.FEEDBACK -> state.feedback.size
                        }
                        FilterPill(
                            text = if (count > 0) "${tab.label} ($count)" else tab.label,
                            selected = state.tab == tab,
                            onClick = { vm.setTab(tab) },
                        )
                    }
                }
            }
            if (state.actionError != null) {
                item(key = "action-error") {
                    AppInlineError(
                        message = state.actionError.orEmpty(),
                        onRetry = vm::clearActionError,
                        retryLabel = "Скрыть",
                    )
                }
            }
            if (state.loading && state.tickets.isEmpty()) {
                item(key = "loading") { SkeletonCardList(count = 3, showHeader = false) }
            } else if (state.error != null && state.tickets.isEmpty()) {
                item(key = "error") {
                    AppErrorView(
                        error = state.error!!,
                        onRetry = vm::load,
                        title = "Не удалось загрузить обращения",
                        modifier = Modifier.fillMaxWidth().heightIn(min = 360.dp),
                    )
                }
            } else {
                when (state.tab) {
                    SupportTab.TICKETS -> ticketsTab(state, vm, onOpenTicket, onNewTicket)
                    SupportTab.REVIEWS -> reviewsTab(state, vm, onRequestDelete = { pendingDelete = it })
                    SupportTab.FEEDBACK -> feedbackTab(state, vm)
                }
            }
        }
    }

    pendingDelete?.let { review ->
        EtDialog(
            title = "Удалить отзыв?",
            message = "Отзыв исчезнет из приложения и из отзывов о продукте. Восстановить его будет нельзя.",
            confirmLabel = "Удалить",
            dismissLabel = "Отмена",
            onConfirm = {
                pendingDelete = null
                vm.deleteReview(review.id)
            },
            onDismiss = { pendingDelete = null },
            destructive = true,
            loading = review.id in state.deletingReviewIds,
            icon = Icons.Rounded.DeleteOutline,
        )
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.ticketsTab(
    state: SupportUiState,
    vm: SupportViewModel,
    onOpenTicket: (String) -> Unit,
    onNewTicket: () -> Unit,
) {
    item(key = "new-ticket") {
        PrimaryButton(
            text = "Новое обращение",
            onClick = onNewTicket,
            modifier = Modifier.fillMaxWidth(),
            icon = Icons.Rounded.Add,
        )
    }
    if (state.tickets.isEmpty()) {
        item(key = "tickets-empty") {
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.SupportAgent, contentDescription = null, tint = ExamTheme.colors.primary, modifier = Modifier.size(28.dp))
                    Spacer(Modifier.width(10.dp))
                    Column(Modifier.weight(1f)) {
                        Text("Обращений пока нет", style = MaterialTheme.typography.titleMedium, color = ExamTheme.colors.onSurface)
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "Если что-то не работает, не хватает функции или ответ тьютора кажется ошибочным — создай обращение. Ответ придёт сюда и в уведомления.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = ExamTheme.colors.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    } else {
        items(state.tickets, key = { it.id }) { ticket ->
            TicketRow(ticket = ticket, onClick = { onOpenTicket(ticket.id) })
        }
    }
}

@Composable
private fun TicketRow(ticket: TicketListItem, onClick: () -> Unit) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth(), onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = ticket.ticketNumber.ifBlank { "Обращение" },
                style = MaterialTheme.typography.labelMedium,
                color = colors.muted,
                modifier = Modifier.weight(1f),
            )
            StatusPill(text = ticket.statusLabel, tone = ticketStatusTone(ticket.status))
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(
                    text = ticket.subject.ifBlank { ticket.categoryLabel },
                    style = MaterialTheme.typography.titleMedium,
                    color = colors.onSurface,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                Spacer(Modifier.height(2.dp))
                Text(
                    text = ticket.categoryLabel,
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurfaceVariant,
                )
            }
            Spacer(Modifier.width(6.dp))
            Icon(Icons.Rounded.ChevronRight, contentDescription = "Открыть обращение", tint = colors.muted, modifier = Modifier.size(20.dp))
        }
        if (ticket.lastMessagePreview.isNotBlank()) {
            Spacer(Modifier.height(6.dp))
            Text(
                text = ticket.lastMessagePreview,
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            val whenText = DateText.formatDateTime(ticket.lastMessageAt ?: ticket.createdAt)
            Text(
                text = listOfNotNull(
                    whenText.takeIf { it.isNotBlank() },
                    "сообщений: ${ticket.messagesCount}",
                    if (ticket.hasAttachments) "есть вложения" else null,
                ).joinToString(" · "),
                style = MaterialTheme.typography.labelMedium,
                color = colors.muted,
            )
        }
    }
}

fun ticketStatusTone(status: String): StatusTone = when (status) {
    "new" -> StatusTone.INFO
    "in_progress" -> StatusTone.INFO
    "waiting_user" -> StatusTone.ACCENT
    "resolved" -> StatusTone.SUCCESS
    "closed" -> StatusTone.NEUTRAL
    else -> StatusTone.NEUTRAL
}

private fun androidx.compose.foundation.lazy.LazyListScope.reviewsTab(
    state: SupportUiState,
    vm: SupportViewModel,
    onRequestDelete: (ReviewItem) -> Unit,
) {
    item(key = "review-form") {
        ExamCard(modifier = Modifier.fillMaxWidth()) {
            Text(text = "ОЦЕНИТЬ «ЭКЗАМТЬЮТОР»", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
            Spacer(Modifier.height(4.dp))
            Text(
                text = "Как тебе учиться с «ЭкзамТьютором»?",
                style = MaterialTheme.typography.titleMedium,
                color = ExamTheme.colors.onSurface,
            )
            Spacer(Modifier.height(4.dp))
            RatingStars(
                rating = state.reviewRating,
                onRatingChange = vm::onReviewRating,
                enabled = !state.reviewSaving,
            )
            Text(
                text = when (state.reviewRating) {
                    1 -> "Плохо"
                    2 -> "Так себе"
                    3 -> "Нормально"
                    4 -> "Хорошо"
                    5 -> "Отлично"
                    else -> "Выбери оценку от 1 до 5"
                },
                style = MaterialTheme.typography.labelMedium,
                color = ExamTheme.colors.onSurfaceVariant,
            )
            Spacer(Modifier.height(8.dp))
            ExamTextField(
                value = state.reviewText,
                onValueChange = vm::onReviewText,
                label = "Комментарий (необязательно)",
                placeholder = "Что помогает, а чего не хватает?",
                enabled = !state.reviewSaving,
                singleLine = false,
                maxLines = 5,
                error = state.reviewError,
            )
            Spacer(Modifier.height(8.dp))
            if (state.reviewSuccess != null) {
                NoticeBanner(text = state.reviewSuccess, tone = NoticeTone.SUCCESS)
                Spacer(Modifier.height(8.dp))
            }
            PrimaryButton(
                text = "Опубликовать отзыв",
                onClick = vm::submitReview,
                modifier = Modifier.fillMaxWidth(),
                loading = state.reviewSaving,
                enabled = state.reviewRating in 1..5,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Отзыв публикуется под твоим именем в приложении и может быть скрыт модератором. Не указывай личные данные.",
                style = MaterialTheme.typography.bodySmall,
                color = ExamTheme.colors.muted,
            )
        }
    }
    item(key = "reviews-title") {
        Text(
            text = "МОИ ОТЗЫВЫ",
            style = MaterialTheme.typography.labelSmall,
            color = ExamTheme.colors.muted,
        )
    }
    if (state.reviews.isEmpty()) {
        item(key = "reviews-empty") {
            Text(
                text = "Ты ещё не оставлял отзыв. Расскажи, что помогает в подготовке, а что стоит улучшить.",
                style = MaterialTheme.typography.bodyMedium,
                color = ExamTheme.colors.onSurfaceVariant,
            )
        }
    } else {
        items(state.reviews, key = { it.id }) { review ->
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    RatingStars(rating = review.rating, starSize = 18.dp)
                    Spacer(Modifier.weight(1f))
                    StatusPill(
                        text = if (review.status == "hidden") "Скрыт модератором" else "Опубликован",
                        tone = if (review.status == "hidden") StatusTone.WARNING else StatusTone.SUCCESS,
                    )
                }
                val reviewText = review.text
                if (!reviewText.isNullOrBlank()) {
                    Spacer(Modifier.height(6.dp))
                    Text(text = reviewText, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                }
                Spacer(Modifier.height(4.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = DateText.formatDateFromIso(review.createdAt),
                        style = MaterialTheme.typography.labelMedium,
                        color = ExamTheme.colors.muted,
                        modifier = Modifier.weight(1f),
                    )
                    EtTextButton(
                        text = if (review.id in state.deletingReviewIds) "Удаляем…" else "Удалить",
                        onClick = { onRequestDelete(review) },
                        destructive = true,
                        enabled = review.id !in state.deletingReviewIds,
                        icon = Icons.Rounded.DeleteOutline,
                    )
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
private fun androidx.compose.foundation.lazy.LazyListScope.feedbackTab(
    state: SupportUiState,
    vm: SupportViewModel,
) {
    item(key = "feedback-form") {
        ExamCard(modifier = Modifier.fillMaxWidth()) {
            Text(text = "ИДЕЯ ИЛИ ПРОБЛЕМА", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
            Spacer(Modifier.height(4.dp))
            Text(
                text = "Что улучшить в «ЭкзамТьюторе»?",
                style = MaterialTheme.typography.titleMedium,
                color = ExamTheme.colors.onSurface,
            )
            Spacer(Modifier.height(8.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                state.meta.feedbackCategories.ifEmpty { SupportLabels.feedbackCategoryFallback }.forEach { category ->
                    FilterPill(
                        text = category.label,
                        selected = state.feedbackCategory == category.value,
                        onClick = { vm.onFeedbackCategory(category.value) },
                        enabled = !state.feedbackSaving,
                    )
                }
            }
            Spacer(Modifier.height(4.dp))
            ExamTextField(
                value = state.feedbackMessage,
                onValueChange = vm::onFeedbackMessage,
                label = "Сообщение",
                placeholder = "Опиши идею, ошибку или пожелание",
                enabled = !state.feedbackSaving,
                singleLine = false,
                maxLines = 6,
                helper = "${state.feedbackMessage.length}/4000",
                error = state.feedbackError,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Text),
            )
            Spacer(Modifier.height(8.dp))
            if (state.feedbackSuccess != null) {
                NoticeBanner(text = state.feedbackSuccess, tone = NoticeTone.SUCCESS)
                Spacer(Modifier.height(8.dp))
            }
            PrimaryButton(
                text = "Отправить",
                onClick = vm::submitFeedback,
                modifier = Modifier.fillMaxWidth(),
                loading = state.feedbackSaving,
                enabled = state.feedbackMessage.trim().length >= 5,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Это не обращение в поддержку: ответ может не прийти. Если нужна помощь — создай обращение во вкладке «Мои обращения».",
                style = MaterialTheme.typography.bodySmall,
                color = ExamTheme.colors.muted,
            )
        }
    }
    item(key = "feedback-title") {
        Text(text = "МОИ СООБЩЕНИЯ", style = MaterialTheme.typography.labelSmall, color = ExamTheme.colors.muted)
    }
    if (state.feedback.isEmpty()) {
        item(key = "feedback-empty") {
            Text(
                text = "Здесь появятся твои идеи и сообщения о проблемах.",
                style = MaterialTheme.typography.bodyMedium,
                color = ExamTheme.colors.onSurfaceVariant,
            )
        }
    } else {
        items(state.feedback, key = { it.id }) { item ->
            ExamCard(modifier = Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    StatusPill(text = item.categoryLabel, tone = StatusTone.INFO)
                    Spacer(Modifier.weight(1f))
                    StatusPill(text = item.statusLabel, tone = StatusTone.NEUTRAL)
                }
                Spacer(Modifier.height(6.dp))
                Text(text = item.message, style = MaterialTheme.typography.bodyMedium, color = ExamTheme.colors.onSurface)
                Spacer(Modifier.height(4.dp))
                Text(
                    text = DateText.formatDateFromIso(item.createdAt),
                    style = MaterialTheme.typography.labelMedium,
                    color = ExamTheme.colors.muted,
                )
            }
        }
    }
}

@Suppress("unused")
private fun unusedSupportOptions(options: List<SupportOption>): List<SupportOption> = options
