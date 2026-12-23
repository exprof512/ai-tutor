package ru.examtutor.feature.components

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import ru.examtutor.core.design.ErrorState
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.isUnauthorized

/** Error state wired to the domain error model. Never exposes HTTP codes or stack traces. */
@Composable
fun AppErrorView(
    error: AppError,
    onRetry: (() -> Unit)?,
    modifier: Modifier = Modifier,
    title: String = "Не удалось загрузить",
    secondaryLabel: String? = null,
    onSecondary: (() -> Unit)? = null,
    retryLabel: String = "Повторить",
) {
    ErrorState(
        title = title,
        message = error.userMessage,
        onRetry = onRetry,
        modifier = modifier,
        isNetwork = error.isNetwork,
        secondaryLabel = secondaryLabel,
        onSecondary = onSecondary,
        retryLabel = retryLabel,
    )
}

/** Compact inline error with an optional manual retry. */
@Composable
fun AppInlineError(
    message: String,
    modifier: Modifier = Modifier,
    onRetry: (() -> Unit)? = null,
    retryLabel: String = "Повторить",
    tone: NoticeTone = NoticeTone.ERROR,
) {
    NoticeBanner(
        text = message,
        modifier = modifier,
        tone = tone,
        actionLabel = if (onRetry != null) retryLabel else null,
        onAction = onRetry,
    )
}

@Composable
fun AppInlineError(
    error: AppError,
    modifier: Modifier = Modifier,
    onRetry: (() -> Unit)? = null,
    retryLabel: String = "Повторить",
    tone: NoticeTone = NoticeTone.ERROR,
) {
    AppInlineError(message = error.userMessage, modifier = modifier, onRetry = onRetry, retryLabel = retryLabel, tone = tone)
}

/** Large root-tab header (title 28sp bold, optional overline + subtitle + trailing action). */
@Composable
fun ScreenHeader(
    title: String,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    overline: String? = null,
    trailing: (@Composable () -> Unit)? = null,
) {
    val colors = ExamTheme.colors
    Column(
        modifier = modifier
            .fillMaxWidth()
            .statusBarsPadding()
            .padding(start = Space.x4, end = Space.x4, top = Space.x4, bottom = Space.x2),
    ) {
        if (overline != null) {
            Text(
                text = overline.uppercase(),
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
            )
            Spacer(Modifier.height(4.dp))
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = title,
                style = MaterialTheme.typography.headlineLarge,
                color = colors.onSurface,
                modifier = Modifier.weight(1f).semantics { heading() },
            )
            if (trailing != null) trailing()
        }
        if (subtitle != null) {
            Spacer(Modifier.height(4.dp))
            Text(
                text = subtitle,
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
        }
    }
}

@Composable
fun FullScreenLoading(modifier: Modifier = Modifier, label: String? = null) {
    val colors = ExamTheme.colors
    Box(modifier = modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            CircularProgressIndicator(color = colors.primary, strokeWidth = 3.dp)
            if (label != null) {
                Spacer(Modifier.height(12.dp))
                Text(label, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
            }
        }
    }
}

/** A small error-wrapper that treats 401 as "session expired" — app-level collector handles nav. */
fun AppError.isSessionError(): Boolean = isUnauthorized

/** Compact info row used on profile/about cards. */
@Composable
fun InfoValueRow(label: String, value: String, modifier: Modifier = Modifier) {
    val colors = ExamTheme.colors
    Row(
        modifier = modifier.fillMaxWidth().padding(vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodyMedium,
            color = colors.onSurfaceVariant,
            modifier = Modifier.weight(1f),
        )
        Spacer(Modifier.height(8.dp))
        Text(
            text = value,
            style = MaterialTheme.typography.titleSmall,
            color = colors.onSurface,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
    }
}
