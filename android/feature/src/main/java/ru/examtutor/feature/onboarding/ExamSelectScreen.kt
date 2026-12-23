package ru.examtutor.feature.onboarding

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import ru.examtutor.core.design.ExamBrandRow
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.ExamType

@Composable
private fun StepLabel(step: Int, total: Int = 3) {
    val colors = ExamTheme.colors
    Text(
        text = "ШАГ $step ИЗ $total",
        style = MaterialTheme.typography.labelSmall,
        color = colors.muted,
        letterSpacing = (0.8).sp,
    )
}

@Composable
fun ExamSelectScreen(onContinue: (ExamType) -> Unit) {
    val colors = ExamTheme.colors
    var selected by rememberSaveable { mutableStateOf<ExamType?>(null) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .windowInsetsPadding(WindowInsets.systemBars)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = Space.x4),
    ) {
        Spacer(Modifier.height(Space.x4))
        Row(verticalAlignment = Alignment.CenterVertically) {
            ExamBrandRow(markSize = 32.dp)
            Spacer(Modifier.weight(1f))
            StepLabel(1)
        }
        Spacer(Modifier.height(Space.x8))
        Text(
            text = "К какому экзамену\nготовимся?",
            style = MaterialTheme.typography.headlineLarge,
            color = colors.onSurface,
        )
        Spacer(Modifier.height(Space.x3))
        Text(
            text = "От экзамена зависят темы, шкала баллов и план подготовки. Выбрать можно один — потом поменяешь в профиле.",
            style = MaterialTheme.typography.bodyLarge,
            color = colors.onSurfaceVariant,
        )
        Spacer(Modifier.height(Space.x6))

        ExamOptionCard(
            examType = ExamType.OGE,
            selected = selected == ExamType.OGE,
            onClick = { selected = ExamType.OGE },
        )
        Spacer(Modifier.height(Space.x3))
        ExamOptionCard(
            examType = ExamType.EGE,
            selected = selected == ExamType.EGE,
            onClick = { selected = ExamType.EGE },
        )
        Spacer(Modifier.height(Space.x5))

        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(
                imageVector = Icons.Rounded.Schedule,
                contentDescription = null,
                tint = colors.muted,
                modifier = Modifier.size(16.dp),
            )
            Spacer(Modifier.width(6.dp))
            Text(
                text = "Пока доступна только математика. Русский язык, физика и информатика — скоро.",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
        Spacer(Modifier.height(Space.x6))

        PrimaryButton(
            text = "Продолжить",
            onClick = { selected?.let(onContinue) },
            enabled = selected != null,
            modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(Space.x6))
    }
}

@Composable
private fun ExamOptionCard(
    examType: ExamType,
    selected: Boolean,
    onClick: () -> Unit,
) {
    val colors = ExamTheme.colors
    val isOge = examType == ExamType.OGE
    Surface(
        selected = selected,
        onClick = onClick,
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(24.dp),
        color = if (selected) colors.primaryContainer else colors.surface,
        contentColor = if (selected) colors.onPrimaryContainer else colors.onSurface,
        border = BorderStroke(if (selected) 2.dp else 1.dp, if (selected) colors.primary else colors.outlineVariant),
    ) {
        Column(Modifier.padding(20.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier
                        .size(52.dp)
                        .clip(RoundedCornerShape(16.dp))
                        .background(if (selected) colors.primary else colors.primaryContainer),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        text = if (isOge) "9" else "11",
                        style = MaterialTheme.typography.titleLarge,
                        fontWeight = FontWeight.Bold,
                        color = if (selected) colors.onPrimary else colors.onPrimaryContainer,
                    )
                }
                Spacer(Modifier.width(14.dp))
                Column(Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = examType.label,
                            style = MaterialTheme.typography.titleLarge,
                            fontWeight = FontWeight.Bold,
                            color = if (selected) colors.onPrimaryContainer else colors.onSurface,
                        )
                        if (!isOge) {
                            Spacer(Modifier.width(8.dp))
                            PillTag(
                                text = "Профиль",
                                containerColor = if (selected) colors.primary else colors.primaryContainer,
                                contentColor = if (selected) colors.onPrimary else colors.onPrimaryContainer,
                            )
                        }
                    }
                    Text(
                        text = if (isOge) "9 класс · Математика" else "11 класс · Математика",
                        style = MaterialTheme.typography.bodyMedium,
                        color = if (selected) colors.onPrimaryContainer.copy(alpha = 0.8f) else colors.onSurfaceVariant,
                    )
                }
                Box(
                    modifier = Modifier
                        .size(26.dp)
                        .clip(CircleShape)
                        .background(if (selected) colors.primary else colors.surface),
                    contentAlignment = Alignment.Center,
                ) {
                    if (selected) {
                        Icon(Icons.Rounded.Check, contentDescription = "Выбрано", tint = colors.onPrimary, modifier = Modifier.size(16.dp))
                    } else {
                        Box(
                            Modifier
                                .size(26.dp)
                                .clip(CircleShape)
                                .background(colors.surfaceVariant),
                        )
                    }
                }
            }
            Spacer(Modifier.height(16.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                PillTag(
                    text = if (isOge) "25 заданий" else "19 заданий",
                    containerColor = if (selected) colors.onPrimary.copy(alpha = 0.14f) else colors.surfaceVariant,
                    contentColor = if (selected) colors.onPrimaryContainer else colors.onSurfaceVariant,
                )
                PillTag(
                    text = "235 минут",
                    containerColor = if (selected) colors.onPrimary.copy(alpha = 0.14f) else colors.surfaceVariant,
                    contentColor = if (selected) colors.onPrimaryContainer else colors.onSurfaceVariant,
                )
                PillTag(
                    text = if (isOge) "до 31 балла" else "до 32 баллов",
                    containerColor = if (selected) colors.onPrimary.copy(alpha = 0.14f) else colors.surfaceVariant,
                    contentColor = if (selected) colors.onPrimaryContainer else colors.onSurfaceVariant,
                )
            }
            Spacer(Modifier.height(12.dp))
            Text(
                text = if (isOge) {
                    "Алгебра, геометрия, вероятность и статистика. Первичные баллы ОГЭ — от 4 до 31."
                } else {
                    "Алгебра, геометрия, функции и начала анализа. Первичные баллы ЕГЭ — от 7 до 32."
                },
                style = MaterialTheme.typography.bodyMedium,
                color = if (selected) colors.onPrimaryContainer else colors.onSurfaceVariant,
            )
        }
    }
}
