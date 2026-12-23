package ru.examtutor.feature.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.CreditCard
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.FamilyRestroom
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Insights
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.MenuBook
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.SupportAgent
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.Radii
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AiReportCreated
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.BillingText
import ru.examtutor.domain.model.HistoryType
import ru.examtutor.domain.model.QuotaInfo
import ru.examtutor.domain.model.TutorSource
import ru.examtutor.domain.model.Verification
import ru.examtutor.domain.model.VerificationText
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.navigation.ParentTab

// ---------------------------------------------------------------------------
// Small shared helpers
// ---------------------------------------------------------------------------

enum class StatusTone { NEUTRAL, INFO, SUCCESS, WARNING, ERROR, ACCENT }

@Composable
fun StatusPill(
    text: String,
    tone: StatusTone = StatusTone.NEUTRAL,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
) {
    val colors = ExamTheme.colors
    val (container, content) = when (tone) {
        StatusTone.NEUTRAL -> colors.surfaceVariant to colors.onSurfaceVariant
        StatusTone.INFO -> colors.primaryContainer to colors.onPrimaryContainer
        StatusTone.SUCCESS -> colors.successContainer to colors.onSuccessContainer
        StatusTone.WARNING -> colors.warningContainer to colors.onWarningContainer
        StatusTone.ERROR -> colors.errorContainer to colors.onErrorContainer
        StatusTone.ACCENT -> colors.accentContainer to colors.onAccentContainer
    }
    PillTag(text = text, modifier = modifier, icon = icon, containerColor = container, contentColor = content)
}

fun humanDuration(ms: Long): String {
    if (ms <= 0) return ""
    val totalSeconds = (ms / 1000).coerceAtLeast(1)
    return when {
        totalSeconds < 60 -> "$totalSeconds с"
        totalSeconds < 3600 -> "${totalSeconds / 60} мин"
        else -> {
            val hours = totalSeconds / 3600
            val minutes = (totalSeconds % 3600) / 60
            if (minutes > 0) "$hours ч $minutes мин" else "$hours ч"
        }
    }
}

fun historyTypeIcon(type: HistoryType): ImageVector = when (type) {
    HistoryType.TUTOR_SESSION -> Icons.Rounded.AutoAwesome
    HistoryType.TASK_ATTEMPT -> Icons.Rounded.MenuBook
    HistoryType.DIAGNOSTIC -> Icons.Rounded.Insights
}

fun historyTypeTone(type: HistoryType): StatusTone = when (type) {
    HistoryType.TUTOR_SESSION -> StatusTone.INFO
    HistoryType.TASK_ATTEMPT -> StatusTone.NEUTRAL
    HistoryType.DIAGNOSTIC -> StatusTone.ACCENT
}

// ---------------------------------------------------------------------------
// Verification badge + details
// ---------------------------------------------------------------------------

@Composable
fun VerificationBadge(verification: Verification?, modifier: Modifier = Modifier) {
    val v = verification?.takeIf { it.hasData } ?: return
    val colors = ExamTheme.colors
    val manual = v.requiresManualReview || v.method == "unverified"
    val wrongVerdict = v.isCorrect == false
    val tone = when {
        wrongVerdict -> StatusTone.ERROR
        manual -> StatusTone.WARNING
        v.method == "ai_review" -> StatusTone.INFO
        else -> StatusTone.SUCCESS
    }
    val (container, content) = when (tone) {
        StatusTone.ERROR -> colors.errorContainer to colors.onErrorContainer
        StatusTone.WARNING -> colors.warningContainer to colors.onWarningContainer
        StatusTone.INFO -> colors.primaryContainer to colors.onPrimaryContainer
        StatusTone.SUCCESS -> colors.successContainer to colors.onSuccessContainer
        else -> colors.surfaceVariant to colors.onSurfaceVariant
    }
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(Radii.pill),
        color = container,
        contentColor = content,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            Icon(
                imageVector = when {
                    wrongVerdict -> Icons.Rounded.ErrorOutline
                    manual -> Icons.Rounded.WarningAmber
                    else -> Icons.Rounded.CheckCircle
                },
                contentDescription = null,
                modifier = Modifier.size(14.dp),
            )
            Text(
                text = if (wrongVerdict) "Ответ неверный · ${v.headline}" else v.headline,
                style = MaterialTheme.typography.labelMedium,
                maxLines = 2,
            )
            val pct = v.confidencePercent
            if (pct != null) {
                Text(
                    text = "· $pct%",
                    style = MaterialTheme.typography.labelMedium,
                    fontWeight = FontWeight.SemiBold,
                )
            }
        }
    }
}

/**
 * Honest verification breakdown: status label, confidence, method, the report's explanation,
 * dimensions and warnings. Never claims "100% verified" without a basis.
 */
@Composable
fun VerificationDetails(
    verification: Verification?,
    modifier: Modifier = Modifier,
    showReferenceAnswer: Boolean = false,
) {
    val v = verification?.takeIf { it.hasData } ?: return
    val colors = ExamTheme.colors
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(Radii.md),
        color = colors.surfaceVariant,
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = if (v.isCorrect == false) Icons.Rounded.ErrorOutline else Icons.Rounded.CheckCircle,
                    contentDescription = null,
                    tint = colors.onSurfaceVariant,
                    modifier = Modifier.size(16.dp),
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = "ПРОВЕРКА ОТВЕТА",
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                    modifier = Modifier.weight(1f),
                )
            }
            Spacer(Modifier.height(6.dp))
            VerificationBadge(v)
            Spacer(Modifier.height(6.dp))
            val pct = v.confidencePercent
            val method = v.methodLabel
            Text(
                text = buildString {
                    if (pct != null) append("Уверенность проверки: $pct%")
                    if (v.method.isNotBlank() && method != v.headline) {
                        if (pct != null) append(" · ")
                        append("метод: $method")
                    }
                },
                style = MaterialTheme.typography.bodySmall,
                color = colors.onSurfaceVariant,
            )
            if (v.explanation.isNotBlank()) {
                Spacer(Modifier.height(6.dp))
                Text(
                    text = v.explanation,
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurface,
                )
            }
            if (showReferenceAnswer && !v.referenceAnswer.isNullOrBlank()) {
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "Эталонный ответ: ${v.referenceAnswer}",
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurface,
                )
            }
            v.dimensions.forEach { dimension ->
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "${dimension.title}: ${dimension.label}",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.onSurface,
                )
            }
            v.warnings.forEach { warning ->
                Spacer(Modifier.height(6.dp))
                Row(verticalAlignment = Alignment.Top) {
                    Icon(
                        imageVector = Icons.Rounded.WarningAmber,
                        contentDescription = null,
                        tint = colors.onWarningContainer,
                        modifier = Modifier.size(15.dp).padding(top = 2.dp),
                    )
                    Spacer(Modifier.width(5.dp))
                    Text(
                        text = warning,
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.onWarningContainer,
                        modifier = Modifier.weight(1f),
                    )
                }
            }
            Spacer(Modifier.height(6.dp))
            Text(
                text = VerificationText.disclaimer(v),
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
    }
}

// ---------------------------------------------------------------------------
// 402 quota / upgrade CTA
// ---------------------------------------------------------------------------

@Composable
fun QuotaUpgradeNotice(
    error: AppError?,
    onUpgrade: (() -> Unit)?,
    modifier: Modifier = Modifier,
    onDismiss: (() -> Unit)? = null,
) {
    val api = error as? AppError.Api ?: return
    val quota = api.quota ?: return
    val isQuota = api.code == "quota_exceeded" || api.code == "cost_limit_reached" || quota.upgradeRequired
    if (!isQuota) return
    val colors = ExamTheme.colors
    val details = buildString {
        if (quota.used != null && quota.limit != null) {
            append("Использовано ${quota.used} из ${quota.limit}")
            if (quota.period.isNotBlank()) append(" (${BillingText.periodLabel(quota.period)})")
            append(". ")
        }
        append("Открой «Подписка и тарифы», чтобы увеличить лимиты.")
    }
    Column(modifier = modifier.fillMaxWidth()) {
        NoticeBanner(
            text = quota.message.ifBlank { error?.userMessage ?: "Лимит на текущем тарифе исчерпан." },
            tone = NoticeTone.WARNING,
            actionLabel = if (onUpgrade != null) "Тарифы" else onDismiss?.let { "Скрыть" },
            onAction = onUpgrade ?: onDismiss,
        )
        Spacer(Modifier.height(4.dp))
        Text(
            text = details,
            style = MaterialTheme.typography.bodySmall,
            color = colors.onSurfaceVariant,
            modifier = Modifier.padding(horizontal = 4.dp),
        )
    }
}

/** Banner for a 402 quota/cost limit when the ViewModel already extracted the quota metadata. */
@Composable
fun QuotaInfoBanner(
    quota: QuotaInfo?,
    onUpgrade: (() -> Unit)?,
    modifier: Modifier = Modifier,
) {
    val q = quota ?: return
    val colors = ExamTheme.colors
    Column(modifier = modifier.fillMaxWidth()) {
        NoticeBanner(
            text = q.message.ifBlank { "Лимит на текущем тарифе исчерпан." },
            tone = NoticeTone.WARNING,
            actionLabel = if (onUpgrade != null) "Тарифы" else null,
            onAction = onUpgrade,
        )
        Spacer(Modifier.height(4.dp))
        Text(
            text = buildString {
                if (q.used != null && q.limit != null) {
                    append("Использовано ${q.used} из ${q.limit}")
                    if (q.period.isNotBlank()) append(" (${BillingText.periodLabel(q.period)})")
                    append(". ")
                }
                append("Открой «Подписка и тарифы», чтобы увеличить лимиты.")
            },
            style = MaterialTheme.typography.bodySmall,
            color = colors.onSurfaceVariant,
            modifier = Modifier.padding(horizontal = 4.dp),
        )
    }
}

// ---------------------------------------------------------------------------
// AI error report dialog
// ---------------------------------------------------------------------------

data class AiReportTarget(
    val sessionId: String,
    val taskId: String?,
    val messageId: String,
    val messageText: String,
    val sources: List<TutorSource>,
    val model: String?,
    val promptVersion: String?,
    val provider: String?,
    val messageCreatedAt: String?,
)

/**
 * Shows exactly what will be sent (one assistant message + its metadata, never the whole
 * history) and posts it to /ai-reports. Optional description only.
 */
@Composable
fun AiReportDialog(
    target: AiReportTarget,
    onDismiss: () -> Unit,
    onSubmit: suspend (String) -> AppResult<AiReportCreated>,
    onReported: (String, String) -> Unit,
) {
    val colors = ExamTheme.colors
    val scope = rememberCoroutineScope()
    var description by remember(target.messageId) { mutableStateOf("") }
    var sending by remember(target.messageId) { mutableStateOf(false) }
    var error by remember(target.messageId) { mutableStateOf<AppError?>(null) }
    var created by remember(target.messageId) { mutableStateOf<AiReportCreated?>(null) }

    AlertDialog(
        onDismissRequest = { if (!sending) onDismiss() },
        shape = RoundedCornerShape(Radii.xl),
        containerColor = colors.surface,
        titleContentColor = colors.onSurface,
        textContentColor = colors.onSurfaceVariant,
        icon = {
            Icon(
                imageVector = if (created != null) Icons.Rounded.CheckCircle else Icons.Rounded.Flag,
                contentDescription = null,
                tint = colors.primary,
            )
        },
        title = {
            Text(
                text = if (created != null) "Обращение создано" else "Сообщить об ошибке в ответе?",
                style = MaterialTheme.typography.titleLarge,
            )
        },
        text = {
            Column(modifier = Modifier.fillMaxWidth().verticalScroll(rememberScrollState())) {
                if (created != null) {
                    Text(
                        text = "Мы получили жалобу на ответ AI. Номер обращения: ${created?.ticketNumber?.ifBlank { created?.ticketId }.orEmpty()}.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurface,
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = "Ответ поддержки появится в разделе «Обратная связь → Мои обращения» и в уведомлениях.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(12.dp))
                    ContextPreview(target = target)
                } else {
                    Text(
                        text = "В поддержку уйдёт только этот ответ тьютора и его метаданные — не вся история диалога. Проверь, что в тексте нет личных данных.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(12.dp))
                    ContextPreview(target = target)
                    Spacer(Modifier.height(12.dp))
                    ExamTextField(
                        value = description,
                        onValueChange = { description = it.take(1500); error = null },
                        label = "Что не так с ответом? (необязательно)",
                        placeholder = "Например: неверный корень или ошибка в объяснении шага",
                        enabled = !sending,
                        singleLine = false,
                        maxLines = 5,
                        helper = "Не указывай фамилию, школу, телефон и другие личные данные.",
                    )
                    if (error != null) {
                        Spacer(Modifier.height(8.dp))
                        AppInlineError(error = error!!)
                    }
                }
            }
        },
        confirmButton = {
            if (created != null) {
                PrimaryButton(
                    text = "Готово",
                    onClick = onDismiss,
                    modifier = Modifier.heightIn(min = 48.dp),
                )
            } else {
                PrimaryButton(
                    text = "Отправить жалобу",
                    onClick = {
                        if (sending) return@PrimaryButton
                        sending = true
                        error = null
                        scope.launch {
                            when (val result = onSubmit(description.trim())) {
                                is AppResult.Success -> {
                                    sending = false
                                    created = result.data
                                    onReported(target.messageId, result.data.ticketNumber)
                                }
                                is AppResult.Failure -> {
                                    sending = false
                                    error = result.error
                                }
                            }
                        }
                    },
                    loading = sending,
                    modifier = Modifier.heightIn(min = 48.dp),
                )
            }
        },
        dismissButton = {
            if (created == null) {
                EtTextButton(text = "Отмена", onClick = onDismiss, enabled = !sending)
            }
        },
    )
}

@Composable
private fun ContextPreview(target: AiReportTarget) {
    val colors = ExamTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(Radii.md),
        color = colors.surfaceVariant,
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            Text(
                text = "ЧТО БУДЕТ ОТПРАВЛЕНО",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Текст ответа тьютора",
                style = MaterialTheme.typography.labelMedium,
                color = colors.onSurfaceVariant,
            )
            Spacer(Modifier.height(2.dp))
            Text(
                text = target.messageText.ifBlank { "(пусто)" },
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurface,
            )
            Spacer(Modifier.height(8.dp))
            HorizontalDivider(thickness = 1.dp, color = colors.outlineVariant)
            Spacer(Modifier.height(8.dp))
            PreviewLine(
                "Источники",
                target.sources
                    .distinctBy { it.documentTitle ?: it.url ?: it.title }
                    .joinToString("; ") { it.title.ifBlank { it.url.orEmpty() } }
                    .ifBlank { "нет" },
            )
            PreviewLine("Модель", target.model ?: "не указана")
            PreviewLine("Версия промпта", target.promptVersion ?: "не указана")
            PreviewLine("Провайдер", target.provider ?: "не указан")
            PreviewLine("Время сообщения", DateText.formatDateTime(target.messageCreatedAt).ifBlank { target.messageCreatedAt ?: "не указано" })
            PreviewLine("ID задания", target.taskId ?: "не указан")
            PreviewLine("ID сессии", target.sessionId)
        }
    }
}

@Composable
private fun PreviewLine(label: String, value: String) {
    val colors = ExamTheme.colors
    Row(modifier = Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
        Text(
            text = "$label: ",
            style = MaterialTheme.typography.bodySmall,
            color = colors.onSurfaceVariant,
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodySmall,
            color = colors.onSurface,
            modifier = Modifier.weight(1f),
        )
    }
}

// ---------------------------------------------------------------------------
// Rating stars
// ---------------------------------------------------------------------------

@Composable
fun RatingStars(
    rating: Int,
    modifier: Modifier = Modifier,
    onRatingChange: ((Int) -> Unit)? = null,
    starSize: Dp = 28.dp,
    enabled: Boolean = true,
) {
    val colors = ExamTheme.colors
    Row(modifier = modifier, verticalAlignment = Alignment.CenterVertically) {
        (1..5).forEach { value ->
            val selected = value <= rating
            val icon = if (selected) Icons.Rounded.Star else Icons.Rounded.StarBorder
            if (onRatingChange != null) {
                IconButton(
                    onClick = { if (enabled) onRatingChange(value) },
                    enabled = enabled,
                    modifier = Modifier.size(48.dp),
                ) {
                    Icon(
                        imageVector = icon,
                        contentDescription = "Оценка $value из 5",
                        tint = if (selected) colors.accent else colors.outline,
                        modifier = Modifier.size(starSize),
                    )
                }
            } else {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = if (selected) colors.accent else colors.outline,
                    modifier = Modifier.size(starSize).padding(end = 2.dp),
                )
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Parent cabinet scaffold
// ---------------------------------------------------------------------------

private fun parentTabIcon(tab: ParentTab): ImageVector = when (tab) {
    ParentTab.CHILDREN -> Icons.Rounded.FamilyRestroom
    ParentTab.SUBSCRIPTION -> Icons.Rounded.CreditCard
    ParentTab.SUPPORT -> Icons.Rounded.SupportAgent
    ParentTab.PROFILE -> Icons.Rounded.Person
}

@Composable
fun ParentScaffold(
    current: ParentTab,
    onSelect: (ParentTab) -> Unit,
    content: @Composable (PaddingValues) -> Unit,
) {
    val colors = ExamTheme.colors
    val largeFont = LocalDensity.current.fontScale >= 1.5f
    Scaffold(
        modifier = Modifier.fillMaxSize(),
        containerColor = colors.bg,
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        bottomBar = {
            Column {
                HorizontalDivider(thickness = 1.dp, color = colors.outlineVariant)
                NavigationBar(
                    containerColor = colors.surface,
                    contentColor = colors.onSurfaceVariant,
                    tonalElevation = 0.dp,
                ) {
                    ParentTab.entries.forEach { tab ->
                        val selected = tab == current
                        val showLabel = !largeFont || selected
                        NavigationBarItem(
                            selected = selected,
                            onClick = { onSelect(tab) },
                            icon = {
                                Icon(
                                    imageVector = parentTabIcon(tab),
                                    contentDescription = if (showLabel) null else tab.label,
                                )
                            },
                            label = if (showLabel) {
                                {
                                    Text(
                                        text = tab.label,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                            } else null,
                            alwaysShowLabel = showLabel,
                            colors = NavigationBarItemDefaults.colors(
                                selectedIconColor = colors.primary,
                                selectedTextColor = colors.primary,
                                indicatorColor = colors.primaryContainer,
                                unselectedIconColor = colors.onSurfaceVariant,
                                unselectedTextColor = colors.onSurfaceVariant,
                            ),
                        )
                    }
                }
            }
        },
        content = content,
    )
}

/** Reusable compact count/summary banner used on root tabs. */
@Composable
fun SoftDivider(modifier: Modifier = Modifier) {
    HorizontalDivider(modifier = modifier, thickness = 1.dp, color = ExamTheme.colors.outlineVariant)
}

@Suppress("unused")
private val unusedIcons = listOf(Icons.Rounded.Home, Icons.Rounded.Link, Icons.Rounded.Check, Icons.Rounded.Close)
