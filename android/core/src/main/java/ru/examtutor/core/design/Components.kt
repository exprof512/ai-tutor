package ru.examtutor.core.design

import android.provider.Settings
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.WifiOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

// ---------------------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------------------

@Composable
fun PrimaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    loading: Boolean = false,
    icon: ImageVector? = null,
    gradient: Boolean = false,
    destructive: Boolean = false,
) {
    val colors = ExamTheme.colors
    val shape = RoundedCornerShape(Radii.md)
    val active = enabled && !loading
    val brush: Brush = when {
        !active -> SolidColor(colors.disabledContainer)
        gradient -> Brush.linearGradient(listOf(colors.heroStart, colors.heroEnd))
        destructive -> SolidColor(colors.error)
        else -> SolidColor(colors.primary)
    }
    val contentColor = when {
        !active -> colors.onDisabled
        destructive -> colors.onError
        else -> colors.onPrimary
    }
    Button(
        onClick = onClick,
        enabled = active,
        modifier = modifier
            .heightIn(min = 52.dp)
            .background(brush, shape),
        shape = shape,
        colors = ButtonDefaults.buttonColors(
            containerColor = Color.Transparent,
            contentColor = contentColor,
            disabledContainerColor = Color.Transparent,
            disabledContentColor = contentColor,
        ),
        elevation = null,
        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 12.dp),
    ) {
        if (loading) {
            CircularProgressIndicator(
                modifier = Modifier.size(18.dp),
                color = contentColor,
                strokeWidth = 2.dp,
                trackColor = Color.Transparent,
            )
            Spacer(Modifier.width(10.dp))
        } else if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(8.dp))
        }
        Text(text = text, style = ExamTextStyles.button, textAlign = TextAlign.Center)
    }
}

@Composable
fun SecondaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    loading: Boolean = false,
    icon: ImageVector? = null,
) {
    val colors = ExamTheme.colors
    val shape = RoundedCornerShape(Radii.md)
    val active = enabled && !loading
    OutlinedButton(
        onClick = onClick,
        enabled = active,
        modifier = modifier.heightIn(min = 52.dp),
        shape = shape,
        border = BorderStroke(1.dp, if (active) colors.outline else colors.outlineVariant),
        colors = ButtonDefaults.outlinedButtonColors(
            containerColor = if (active) colors.surface else colors.disabledContainer,
            contentColor = colors.primary,
            disabledContentColor = colors.onDisabled,
            disabledContainerColor = colors.disabledContainer,
        ),
        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 12.dp),
    ) {
        if (loading) {
            CircularProgressIndicator(
                modifier = Modifier.size(18.dp),
                color = colors.primary,
                strokeWidth = 2.dp,
                trackColor = Color.Transparent,
            )
            Spacer(Modifier.width(10.dp))
        } else if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(8.dp))
        }
        Text(text = text, style = ExamTextStyles.button, textAlign = TextAlign.Center)
    }
}

@Composable
fun EtTextButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    destructive: Boolean = false,
    icon: ImageVector? = null,
) {
    val colors = ExamTheme.colors
    TextButton(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.heightIn(min = 48.dp),
        shape = RoundedCornerShape(Radii.sm),
        colors = ButtonDefaults.textButtonColors(
            contentColor = if (destructive) colors.error else colors.primary,
            disabledContentColor = colors.onDisabled,
        ),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
        }
        Text(text = text, style = ExamTextStyles.buttonSmall, textAlign = TextAlign.Center)
    }
}

@Composable
fun EtIconButton(
    icon: ImageVector,
    contentDescription: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    tint: Color? = null,
) {
    val colors = ExamTheme.colors
    IconButton(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.size(48.dp),
    ) {
        Icon(
            imageVector = icon,
            contentDescription = contentDescription,
            tint = if (enabled) (tint ?: colors.onSurfaceVariant) else colors.onDisabled,
            modifier = Modifier.size(24.dp),
        )
    }
}

// ---------------------------------------------------------------------------
// Cards, chips, sections
// ---------------------------------------------------------------------------

@Composable
fun ExamCard(
    modifier: Modifier = Modifier,
    onClick: (() -> Unit)? = null,
    containerColor: Color? = null,
    borderColor: Color? = null,
    contentPadding: PaddingValues = PaddingValues(16.dp),
    shape: RoundedCornerShape = RoundedCornerShape(Radii.lg),
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = ExamTheme.colors
    val bg = containerColor ?: colors.surface
    val border = BorderStroke(1.dp, borderColor ?: colors.outlineVariant)
    if (onClick != null) {
        Surface(
            onClick = onClick,
            modifier = modifier,
            shape = shape,
            color = bg,
            border = border,
        ) {
            Column(modifier = Modifier.padding(contentPadding), content = content)
        }
    } else {
        Surface(
            modifier = modifier,
            shape = shape,
            color = bg,
            border = border,
        ) {
            Column(modifier = Modifier.padding(contentPadding), content = content)
        }
    }
}

@Composable
fun PillTag(
    text: String,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    containerColor: Color? = null,
    contentColor: Color? = null,
) {
    val colors = ExamTheme.colors
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(Radii.pill),
        color = containerColor ?: colors.surfaceVariant,
        contentColor = contentColor ?: colors.onSurfaceVariant,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            if (icon != null) {
                Icon(icon, contentDescription = null, modifier = Modifier.size(14.dp))
            }
            Text(text = text, style = MaterialTheme.typography.labelMedium, maxLines = 2)
        }
    }
}

/** Selectable filter chip: 48dp touch target, visual pill ~36dp, wraps text at large font scale. */
@Composable
fun FilterPill(
    text: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    icon: ImageVector? = null,
) {
    val colors = ExamTheme.colors
    Box(modifier = modifier.heightIn(min = 48.dp), contentAlignment = Alignment.CenterStart) {
        Surface(
            selected = selected,
            onClick = onClick,
            enabled = enabled,
            shape = RoundedCornerShape(Radii.pill),
            color = when {
                !enabled -> colors.disabledContainer
                selected -> colors.primaryContainer
                else -> colors.surface
            },
            contentColor = when {
                !enabled -> colors.onDisabled
                selected -> colors.onPrimaryContainer
                else -> colors.onSurfaceVariant
            },
            border = if (selected || !enabled) null else BorderStroke(1.dp, colors.outline),
        ) {
            Row(
                modifier = Modifier.heightIn(min = 36.dp).padding(horizontal = 12.dp, vertical = 7.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                when {
                    selected -> Icon(Icons.Rounded.Check, contentDescription = null, modifier = Modifier.size(16.dp))
                    icon != null -> Icon(icon, contentDescription = null, modifier = Modifier.size(16.dp))
                }
                Text(text = text, style = ExamTextStyles.buttonSmall)
            }
        }
    }
}

@Composable
fun SectionTitle(
    title: String,
    modifier: Modifier = Modifier,
    overline: String? = null,
    trailing: (@Composable () -> Unit)? = null,
) {
    val colors = ExamTheme.colors
    Row(
        modifier = modifier.fillMaxWidth(),
        verticalAlignment = Alignment.Bottom,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            if (overline != null) {
                Text(
                    text = overline.uppercase(),
                    style = MaterialTheme.typography.labelSmall,
                    color = colors.muted,
                    modifier = Modifier.semantics { heading() },
                )
                Spacer(Modifier.height(2.dp))
            }
            Text(
                text = title,
                style = MaterialTheme.typography.titleMedium,
                color = colors.onSurface,
                modifier = Modifier.semantics { heading() },
            )
        }
        if (trailing != null) trailing()
    }
}

// ---------------------------------------------------------------------------
// Top bar
// ---------------------------------------------------------------------------

@Composable
fun EtTopBar(
    title: String,
    modifier: Modifier = Modifier,
    onBack: (() -> Unit)? = null,
    onClose: (() -> Unit)? = null,
    subtitle: String? = null,
    actions: @Composable RowScope.() -> Unit = {},
) {
    val colors = ExamTheme.colors
    Row(
        modifier = modifier
            .fillMaxWidth()
            .statusBarsPadding()
            .heightIn(min = 56.dp)
            .padding(horizontal = 8.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (onBack != null) {
            EtIconButton(Icons.AutoMirrored.Rounded.ArrowBack, "Назад", onBack)
        }
        if (onClose != null) {
            EtIconButton(Icons.Rounded.Close, "Закрыть", onClose)
        }
        Column(
            modifier = Modifier
                .weight(1f)
                .padding(start = if (onBack == null && onClose == null) 8.dp else 0.dp),
        ) {
            Text(
                text = title,
                style = MaterialTheme.typography.titleLarge,
                color = colors.onSurface,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.semantics { heading() },
            )
            if (!subtitle.isNullOrBlank()) {
                Text(
                    text = subtitle,
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
        actions()
    }
}

// ---------------------------------------------------------------------------
// Progress
// ---------------------------------------------------------------------------

@Composable
fun EtLinearProgress(
    progress: Float,
    modifier: Modifier = Modifier,
    color: Color? = null,
    trackColor: Color? = null,
    height: Dp = 6.dp,
    contentDescription: String? = null,
) {
    val colors = ExamTheme.colors
    val target = progress.coerceIn(0f, 1f)
    val animated by animateFloatAsState(
        targetValue = target,
        animationSpec = tween(durationMillis = Motion.LONG, easing = FastOutSlowInEasing),
        label = "linearProgress",
    )
    val shape = RoundedCornerShape(Radii.pill)
    Box(
        modifier = modifier
            .fillMaxWidth()
            .height(height)
            .clip(shape)
            .background(trackColor ?: colors.outlineVariant)
            .semantics {
                progressBarRangeInfo = ProgressBarRangeInfo(target, 0f..1f)
                if (contentDescription != null) this.contentDescription = contentDescription
            },
    ) {
        if (target > 0f) {
            Box(
                modifier = Modifier
                    .fillMaxWidth(animated.coerceAtLeast(0.01f))
                    .height(height)
                    .background(color ?: colors.primary, shape),
            )
        }
    }
}

/**
 * Circular readiness indicator. Pass `progress = null` for the insufficient-data state:
 * a dashed neutral track is drawn, never "0%".
 */
@Composable
fun ProgressRing(
    progress: Float?,
    modifier: Modifier = Modifier,
    size: Dp = 136.dp,
    strokeWidth: Dp = 10.dp,
    color: Color? = null,
    trackColor: Color? = null,
    contentDescription: String? = null,
    content: @Composable BoxScope.() -> Unit = {},
) {
    val colors = ExamTheme.colors
    val target = (progress ?: 0f).coerceIn(0f, 1f)
    val animated by animateFloatAsState(
        targetValue = target,
        animationSpec = tween(durationMillis = Motion.LONG, easing = FastOutSlowInEasing),
        label = "ringProgress",
    )
    Box(
        modifier = modifier
            .size(size)
            .semantics(mergeDescendants = true) {
                if (contentDescription != null) this.contentDescription = contentDescription
            },
        contentAlignment = Alignment.Center,
    ) {
        Canvas(Modifier.fillMaxSize()) {
            val stroke = strokeWidth.toPx()
            val inset = stroke / 2f
            val arcSize = Size(this.size.width - stroke, this.size.height - stroke)
            val topLeft = Offset(inset, inset)
            if (progress == null) {
                drawArc(
                    color = trackColor ?: colors.outline,
                    startAngle = 0f,
                    sweepAngle = 360f,
                    useCenter = false,
                    topLeft = topLeft,
                    size = arcSize,
                    style = Stroke(
                        width = stroke,
                        cap = StrokeCap.Round,
                        pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 14f), 0f),
                    ),
                )
            } else {
                drawArc(
                    color = trackColor ?: colors.outlineVariant,
                    startAngle = 0f,
                    sweepAngle = 360f,
                    useCenter = false,
                    topLeft = topLeft,
                    size = arcSize,
                    style = Stroke(width = stroke, cap = StrokeCap.Round),
                )
                drawArc(
                    color = color ?: colors.primary,
                    startAngle = -90f,
                    sweepAngle = 360f * animated,
                    useCenter = false,
                    topLeft = topLeft,
                    size = arcSize,
                    style = Stroke(width = stroke, cap = StrokeCap.Round),
                )
            }
        }
        content()
    }
}

@Composable
fun StatTile(
    icon: ImageVector,
    label: String,
    value: String,
    modifier: Modifier = Modifier,
    unit: String? = null,
    accent: Color? = null,
) {
    val colors = ExamTheme.colors
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(Radii.lg),
        color = colors.surface,
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = accent ?: colors.secondary,
                    modifier = Modifier.size(18.dp),
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = label,
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.onSurfaceVariant,
                    modifier = Modifier.weight(1f),
                )
            }
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.Bottom) {
                Text(
                    text = value,
                    style = ExamTextStyles.statNumber,
                    color = colors.onSurface,
                    maxLines = 1,
                )
                if (unit != null) {
                    Spacer(Modifier.width(4.dp))
                    Text(
                        text = unit,
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.muted,
                        modifier = Modifier.padding(bottom = 3.dp),
                    )
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Feedback: banners, empty & error states, skeleton, dialog
// ---------------------------------------------------------------------------

enum class NoticeTone { ERROR, WARNING, INFO, SUCCESS }

@Composable
fun NoticeBanner(
    text: String,
    modifier: Modifier = Modifier,
    tone: NoticeTone = NoticeTone.ERROR,
    icon: ImageVector? = null,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
    loadingAction: Boolean = false,
) {
    val colors = ExamTheme.colors
    val container = when (tone) {
        NoticeTone.ERROR -> colors.errorContainer
        NoticeTone.WARNING -> colors.warningContainer
        NoticeTone.INFO -> colors.primaryContainer
        NoticeTone.SUCCESS -> colors.successContainer
    }
    val content = when (tone) {
        NoticeTone.ERROR -> colors.onErrorContainer
        NoticeTone.WARNING -> colors.onWarningContainer
        NoticeTone.INFO -> colors.onPrimaryContainer
        NoticeTone.SUCCESS -> colors.onSuccessContainer
    }
    val defaultIcon = when (tone) {
        NoticeTone.ERROR -> Icons.Rounded.ErrorOutline
        NoticeTone.WARNING -> Icons.Rounded.ErrorOutline
        NoticeTone.INFO -> Icons.Rounded.ErrorOutline
        NoticeTone.SUCCESS -> Icons.Rounded.Check
    }
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(Radii.md),
        color = container,
        contentColor = content,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = icon ?: defaultIcon,
                contentDescription = null,
                tint = content,
                modifier = Modifier.size(20.dp),
            )
            Spacer(Modifier.width(10.dp))
            Text(
                text = text,
                style = MaterialTheme.typography.bodyMedium,
                color = content,
                modifier = Modifier.weight(1f),
            )
            if (actionLabel != null && onAction != null) {
                Spacer(Modifier.width(4.dp))
                if (loadingAction) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(18.dp).padding(2.dp),
                        color = content,
                        strokeWidth = 2.dp,
                        trackColor = Color.Transparent,
                    )
                } else {
                    TextButton(
                        onClick = onAction,
                        modifier = Modifier.heightIn(min = 48.dp),
                        colors = ButtonDefaults.textButtonColors(contentColor = content),
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                    ) {
                        Text(actionLabel, style = ExamTextStyles.buttonSmall)
                    }
                }
            }
        }
    }
}

@Composable
fun EmptyState(
    icon: ImageVector,
    title: String,
    body: String,
    modifier: Modifier = Modifier,
    primaryLabel: String? = null,
    onPrimary: (() -> Unit)? = null,
    secondaryLabel: String? = null,
    onSecondary: (() -> Unit)? = null,
) {
    val colors = ExamTheme.colors
    Column(
        modifier = modifier
            .fillMaxWidth()
            .padding(vertical = Space.x8, horizontal = Space.x4),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            modifier = Modifier
                .size(88.dp)
                .background(colors.surfaceVariant, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            Icon(icon, contentDescription = null, tint = colors.primary, modifier = Modifier.size(40.dp))
        }
        Spacer(Modifier.height(16.dp))
        Text(
            text = title,
            style = MaterialTheme.typography.titleMedium,
            color = colors.onSurface,
            textAlign = TextAlign.Center,
            modifier = Modifier.semantics { heading() },
        )
        Spacer(Modifier.height(8.dp))
        Text(
            text = body,
            style = MaterialTheme.typography.bodyMedium,
            color = colors.onSurfaceVariant,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = 320.dp),
        )
        if (primaryLabel != null && onPrimary != null) {
            Spacer(Modifier.height(20.dp))
            PrimaryButton(text = primaryLabel, onClick = onPrimary, modifier = Modifier.fillMaxWidth())
        }
        if (secondaryLabel != null && onSecondary != null) {
            Spacer(Modifier.height(4.dp))
            EtTextButton(text = secondaryLabel, onClick = onSecondary)
        }
    }
}

@Composable
fun ErrorState(
    title: String,
    message: String,
    onRetry: (() -> Unit)?,
    modifier: Modifier = Modifier,
    isNetwork: Boolean = false,
    secondaryLabel: String? = null,
    onSecondary: (() -> Unit)? = null,
    retryLabel: String = "Повторить",
) {
    EmptyState(
        icon = if (isNetwork) Icons.Rounded.WifiOff else Icons.Rounded.ErrorOutline,
        title = title,
        body = message,
        modifier = modifier,
        primaryLabel = if (onRetry != null) retryLabel else null,
        onPrimary = onRetry,
        secondaryLabel = secondaryLabel,
        onSecondary = onSecondary,
    )
}

@Composable
fun SkeletonBlock(
    modifier: Modifier = Modifier,
    shape: RoundedCornerShape = RoundedCornerShape(Radii.xs),
) {
    val colors = ExamTheme.colors
    val context = LocalContext.current
    val reduceMotion = remember {
        runCatching {
            Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f
        }.getOrDefault(false)
    }
    val alpha = if (reduceMotion) 0.65f else {
        val transition = rememberInfiniteTransition(label = "skeleton")
        val value by transition.animateFloat(
            initialValue = 0.45f,
            targetValue = 0.9f,
            animationSpec = infiniteRepeatable(
                animation = tween(durationMillis = Motion.PULSE, easing = LinearEasing),
                repeatMode = RepeatMode.Reverse,
            ),
            label = "skeletonAlpha",
        )
        value
    }
    Box(
        modifier = modifier
            .clip(shape)
            .background(colors.surfaceVariant.copy(alpha = alpha)),
    )
}

/** Simple block skeleton used by list/detail screens while the first load is in flight. */
@Composable
fun SkeletonCardList(
    modifier: Modifier = Modifier,
    count: Int = 3,
    showHeader: Boolean = true,
) {
    Column(
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.x4),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (showHeader) {
            SkeletonBlock(Modifier.fillMaxWidth(0.55f).height(30.dp), RoundedCornerShape(Radii.xs))
            SkeletonBlock(Modifier.fillMaxWidth(0.8f).height(16.dp), RoundedCornerShape(Radii.xs))
            Spacer(Modifier.height(4.dp))
        }
        repeat(count) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(Radii.lg))
                    .background(ExamTheme.colors.surface)
                    .border(1.dp, ExamTheme.colors.outlineVariant, RoundedCornerShape(Radii.lg))
                    .padding(16.dp),
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SkeletonBlock(Modifier.width(54.dp).height(22.dp), RoundedCornerShape(Radii.pill))
                        SkeletonBlock(Modifier.width(72.dp).height(22.dp), RoundedCornerShape(Radii.pill))
                    }
                    SkeletonBlock(Modifier.fillMaxWidth(0.85f).height(18.dp), RoundedCornerShape(Radii.xs))
                    SkeletonBlock(Modifier.fillMaxWidth().height(14.dp), RoundedCornerShape(Radii.xs))
                    SkeletonBlock(Modifier.fillMaxWidth(0.6f).height(14.dp), RoundedCornerShape(Radii.xs))
                }
            }
        }
    }
}

@Composable
fun EtDialog(
    title: String,
    message: String,
    confirmLabel: String,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
    dismissLabel: String = "Отмена",
    destructive: Boolean = false,
    loading: Boolean = false,
    confirmEnabled: Boolean = true,
    icon: ImageVector? = null,
) {
    val colors = ExamTheme.colors
    AlertDialog(
        onDismissRequest = { if (!loading) onDismiss() },
        shape = RoundedCornerShape(Radii.xl),
        containerColor = colors.surface,
        titleContentColor = colors.onSurface,
        textContentColor = colors.onSurfaceVariant,
        icon = icon?.let {
            {
                Icon(
                    imageVector = it,
                    contentDescription = null,
                    tint = if (destructive) colors.error else colors.primary,
                )
            }
        },
        title = { Text(text = title, style = MaterialTheme.typography.titleLarge) },
        text = { Text(text = message, style = MaterialTheme.typography.bodyMedium) },
        confirmButton = {
            PrimaryButton(
                text = confirmLabel,
                onClick = onConfirm,
                enabled = confirmEnabled,
                loading = loading,
                destructive = destructive,
                modifier = Modifier.heightIn(min = 48.dp),
            )
        },
        dismissButton = {
            EtTextButton(text = dismissLabel, onClick = onDismiss, enabled = !loading)
        },
    )
}

// ---------------------------------------------------------------------------
// Text field
// ---------------------------------------------------------------------------

@Composable
fun ExamTextField(
    value: String,
    onValueChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    placeholder: String = "",
    label: String? = null,
    error: String? = null,
    helper: String? = null,
    enabled: Boolean = true,
    readOnly: Boolean = false,
    singleLine: Boolean = true,
    maxLines: Int = if (singleLine) 1 else 5,
    minLines: Int = 1,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
    keyboardActions: KeyboardActions = KeyboardActions.Default,
    visualTransformation: VisualTransformation = VisualTransformation.None,
    leadingIcon: ImageVector? = null,
    trailingIcon: (@Composable () -> Unit)? = null,
    textStyle: TextStyle = MaterialTheme.typography.bodyLarge,
) {
    val colors = ExamTheme.colors
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        modifier = modifier.fillMaxWidth(),
        enabled = enabled,
        readOnly = readOnly,
        textStyle = textStyle,
        placeholder = {
            Text(
                text = placeholder,
                style = textStyle,
                color = colors.muted,
                maxLines = if (singleLine) 1 else 4,
                overflow = TextOverflow.Ellipsis,
            )
        },
        label = label?.let { { Text(text = it, style = MaterialTheme.typography.bodyMedium) } },
        leadingIcon = leadingIcon?.let { { Icon(it, contentDescription = null, modifier = Modifier.size(20.dp)) } },
        trailingIcon = trailingIcon,
        supportingText = if (error != null || helper != null) {
            {
                if (error != null) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.ErrorOutline, contentDescription = null, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(4.dp))
                        Text(error, style = MaterialTheme.typography.labelMedium)
                    }
                } else if (helper != null) {
                    Text(helper, style = MaterialTheme.typography.labelMedium, color = colors.muted)
                }
            }
        } else null,
        isError = error != null,
        singleLine = singleLine,
        maxLines = maxLines,
        minLines = minLines,
        shape = RoundedCornerShape(Radii.md),
        keyboardOptions = keyboardOptions,
        keyboardActions = keyboardActions,
        visualTransformation = visualTransformation,
        colors = OutlinedTextFieldDefaults.colors(
            focusedContainerColor = colors.surface,
            unfocusedContainerColor = colors.surface,
            disabledContainerColor = colors.disabledContainer,
            errorContainerColor = colors.surface,
            cursorColor = colors.primary,
        ),
    )
}

/** Full-width bottom action area that respects the navigation bar / IME insets. */
@Composable
fun BottomActionBar(
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = ExamTheme.colors
    Surface(
        modifier = modifier.fillMaxWidth(),
        color = colors.bg,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(horizontal = Space.x4, vertical = Space.x3),
            content = content,
        )
    }
}
