package ru.examtutor.core.design

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.unit.dp

val LocalExamColors = staticCompositionLocalOf { LightExamColors }

/** Access point for brand tokens: `ExamTheme.colors.primary`, etc. */
object ExamTheme {
    val colors: ExamColors
        @Composable get() = LocalExamColors.current
}

/** Spacing tokens from docs/DESIGN_SYSTEM.md §4.1. */
object Space {
    val x1 = 4.dp
    val x2 = 8.dp
    val x3 = 12.dp
    val x4 = 16.dp
    val x5 = 20.dp
    val x6 = 24.dp
    val x8 = 32.dp
    val x10 = 40.dp
    val x12 = 48.dp
}

/** Corner radii from docs/DESIGN_SYSTEM.md §4.3. */
object Radii {
    val xs = 8.dp
    val sm = 12.dp
    val md = 14.dp
    val lg = 20.dp
    val xl = 24.dp
    val sheet = 28.dp
    val pill = 999.dp
}

/** Motion tokens (§7). All durations are short and functional. */
object Motion {
    const val INSTANT = 80
    const val FAST = 120
    const val SHORT = 180
    const val MEDIUM = 260
    const val LONG = 360
    const val PULSE = 1100
}

private fun schemeFrom(c: ExamColors): ColorScheme {
    val base = if (c.isDark) darkColorScheme() else lightColorScheme()
    return base.copy(
        primary = c.primary,
        onPrimary = c.onPrimary,
        primaryContainer = c.primaryContainer,
        onPrimaryContainer = c.onPrimaryContainer,
        inversePrimary = c.primaryContainer,
        secondary = c.secondary,
        onSecondary = c.onSecondary,
        secondaryContainer = c.secondaryContainer,
        onSecondaryContainer = c.onSecondaryContainer,
        tertiary = c.accent,
        onTertiary = c.onAccent,
        tertiaryContainer = c.accentContainer,
        onTertiaryContainer = c.onAccentContainer,
        background = c.bg,
        onBackground = c.onSurface,
        surface = c.surface,
        onSurface = c.onSurface,
        surfaceVariant = c.surfaceVariant,
        onSurfaceVariant = c.onSurfaceVariant,
        surfaceTint = c.primary,
        inverseSurface = c.onSurface,
        inverseOnSurface = c.surface,
        error = c.error,
        onError = c.onError,
        errorContainer = c.errorContainer,
        onErrorContainer = c.onErrorContainer,
        outline = c.outline,
        outlineVariant = c.outlineVariant,
        scrim = c.scrim,
        surfaceBright = c.surface,
        surfaceDim = c.bg,
        surfaceContainerLowest = c.bg,
        surfaceContainerLow = c.surface,
        surfaceContainer = c.surface,
        surfaceContainerHigh = c.surfaceHigh,
        surfaceContainerHighest = c.surfaceHigh,
    )
}

private val ExamShapes = Shapes(
    extraSmall = RoundedCornerShape(Radii.xs),
    small = RoundedCornerShape(Radii.sm),
    medium = RoundedCornerShape(Radii.md),
    large = RoundedCornerShape(Radii.lg),
    extraLarge = RoundedCornerShape(Radii.xl),
)

/**
 * ExamTutor theme: fixed brand palette (no dynamic color), light/dark.
 * `darkTheme` is derived from the persisted ThemeMode in the app shell.
 */
@Composable
fun ExamTutorTheme(
    darkTheme: Boolean,
    content: @Composable () -> Unit,
) {
    val examColors = if (darkTheme) DarkExamColors else LightExamColors
    val colorScheme = remember(darkTheme) { schemeFrom(examColors) }
    CompositionLocalProvider(LocalExamColors provides examColors) {
        MaterialTheme(
            colorScheme = colorScheme,
            typography = ExamTypography,
            shapes = ExamShapes,
            content = content,
        )
    }
}
