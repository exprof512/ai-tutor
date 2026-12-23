package ru.examtutor.feature.components

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Insights
import androidx.compose.material.icons.rounded.Map
import androidx.compose.material.icons.rounded.MenuBook
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.feature.navigation.MainTab

private fun tabIcon(tab: MainTab): ImageVector = when (tab) {
    MainTab.HOME -> Icons.Rounded.Home
    MainTab.PLAN -> Icons.Rounded.Map
    MainTab.CATALOG -> Icons.Rounded.MenuBook
    MainTab.PROGRESS -> Icons.Rounded.Insights
    MainTab.PROFILE -> Icons.Rounded.Person
}

/**
 * Scaffold shared by the five root tabs: status bar is handled inside screens (header uses
 * statusBarsPadding), bottom nav handles navigation-bar insets via M3 NavigationBar defaults.
 * At fontScale >= 1.5 labels collapse to icons (selected tab keeps its label) so "Профиль"
 * never gets truncated; every item keeps its full name in contentDescription.
 */
@Composable
fun MainScaffold(
    current: MainTab,
    onSelect: (MainTab) -> Unit,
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
                    MainTab.entries.forEach { tab ->
                        val selected = tab == current
                        val showLabel = !largeFont || selected
                        NavigationBarItem(
                            selected = selected,
                            onClick = { onSelect(tab) },
                            icon = {
                                Icon(
                                    imageVector = tabIcon(tab),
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

/** Bottom padding for scrollable tab content: navigation bar + a comfortable 16dp gap. */
@Composable
fun tabBottomPadding(extra: Int = 16): PaddingValues {
    return PaddingValues(bottom = (16 + extra).dp)
}
