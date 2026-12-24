package ru.examtutor.feature.onboarding

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Functions
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.ExamBrandRow
import ru.examtutor.core.design.ExamMark
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.ProgressRing
import ru.examtutor.core.design.Radii
import ru.examtutor.core.design.Space
import ru.examtutor.domain.repository.UserPreferencesRepository
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import javax.inject.Inject

@HiltViewModel
class OnboardingViewModel @Inject constructor(
    private val prefs: UserPreferencesRepository,
) : ViewModel() {
    private val _done = MutableStateFlow(false)
    val done: StateFlow<Boolean> = _done.asStateFlow()

    private val _finishing = MutableStateFlow(false)
    val finishing: StateFlow<Boolean> = _finishing.asStateFlow()

    fun finish() {
        if (_finishing.value) return
        _finishing.value = true
        viewModelScope.launch {
            runCatching { prefs.setOnboardingSeen(true) }
            _done.value = true
        }
    }
}

private data class Slide(val title: String, val body: String)

private val slides = listOf(
    Slide(
        title = "Персональный ИИ-репетитор по математике",
        body = "Готовься к ОГЭ и ЕГЭ в своём темпе: короткая диагностика покажет, что ты уже умеешь, а что стоит подтянуть. Без оценок и сравнений.",
    ),
    Slide(
        title = "Тьютор ведёт, а не решает за тебя",
        body = "Он задаёт наводящие вопросы, даёт подсказки по одной и помогает дойти до ответа самому.",
    ),
    Slide(
        title = "План до экзамена — по шагам",
        body = "Каждый день — понятный следующий шаг. План меняется вместе с твоими результатами.",
    ),
)

@Composable
fun OnboardingScreen(onFinished: () -> Unit) {
    val vm: OnboardingViewModel = hiltViewModel()
    val done by vm.done.collectAsStateWithLifecycle()
    val finishing by vm.finishing.collectAsStateWithLifecycle()
    LaunchedEffect(done) { if (done) onFinished() }

    val colors = ExamTheme.colors
    val pagerState = rememberPagerState(pageCount = { slides.size })
    val scope = rememberCoroutineScope()

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .systemBarsPadding()
            .navigationBarsPadding(),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = Space.x4, vertical = Space.x2),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            ExamBrandRow(markSize = 34.dp)
            Spacer(Modifier.weight(1f))
            EtTextButton(text = "Пропустить", onClick = vm::finish, enabled = !finishing)
        }

        HorizontalPager(
            state = pagerState,
            modifier = Modifier.weight(1f).fillMaxWidth(),
        ) { page ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = Space.x5),
            ) {
                Spacer(Modifier.height(Space.x2))
                OnboardingArt(page)
                Spacer(Modifier.height(Space.x5))
                Text(
                    text = slides[page].title,
                    style = MaterialTheme.typography.headlineMedium,
                    color = colors.onSurface,
                    textAlign = TextAlign.Start,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(Space.x3))
                Text(
                    text = slides[page].body,
                    style = MaterialTheme.typography.bodyLarge,
                    color = colors.onSurfaceVariant,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(Space.x4))
            }
        }

        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = Space.x5)
                .padding(bottom = Space.x4),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                repeat(slides.size) { index ->
                    val active = pagerState.currentPage == index
                    Box(
                        modifier = Modifier
                            .height(8.dp)
                            .width(if (active) 26.dp else 8.dp)
                            .clip(RoundedCornerShape(Radii.pill))
                            .background(if (active) colors.primary else colors.outlineVariant),
                    )
                }
            }
            Spacer(Modifier.height(Space.x5))
            val last = pagerState.currentPage == slides.size - 1
            PrimaryButton(
                text = if (last) "Начать" else "Далее",
                loading = finishing,
                onClick = {
                    if (last) {
                        vm.finish()
                    } else {
                        scope.launch { pagerState.animateScrollToPage(pagerState.currentPage + 1) }
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(Space.x1))
            EtTextButton(text = "Уже есть аккаунт", onClick = vm::finish, enabled = !finishing)
        }
    }
}

@Composable
private fun OnboardingArt(page: Int) {
    val colors = ExamTheme.colors
    Box(
        modifier = Modifier.fillMaxWidth().height(286.dp),
        contentAlignment = Alignment.Center,
    ) {
        Box(
            modifier = Modifier
                .size(246.dp)
                .clip(CircleShape)
                .background(colors.primaryContainer.copy(alpha = 0.65f)),
        )
        when (page) {
            0 -> ReadinessArt()
            1 -> TutorArt()
            else -> PlanArt()
        }
    }
}

@Composable
private fun MiniCard(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val colors = ExamTheme.colors
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(Radii.lg),
        color = colors.surface,
        border = BorderStroke(1.dp, colors.outlineVariant),
        shadowElevation = 2.dp,
    ) {
        content()
    }
}

@Composable
private fun ReadinessArt() {
    val colors = ExamTheme.colors
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        MiniCard(Modifier.width(286.dp)) {
            Column(Modifier.padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Твой ориентир", style = MaterialTheme.typography.titleSmall, color = colors.onSurface, modifier = Modifier.weight(1f))
                    PillTag("после диагностики", containerColor = colors.secondaryContainer, contentColor = colors.onSecondaryContainer)
                }
                Spacer(Modifier.height(12.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    ProgressRing(progress = 0.58f, size = 108.dp, strokeWidth = 10.dp) {
                        Column(horizontalAlignment = Alignment.CenterHorizontally) {
                            Text("58%", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold, color = colors.onSurface)
                            Text("готовность", style = MaterialTheme.typography.labelSmall, color = colors.muted)
                        }
                    }
                    Spacer(Modifier.width(14.dp))
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                        ArtBar("Числа", 0.72f, colors.secondary)
                        ArtBar("Уравнения", 0.45f, colors.primary)
                        ArtBar("Геометрия", 0.30f, colors.accent)
                    }
                }
                Spacer(Modifier.height(12.dp))
                Text(
                    "Ответы сами покажут, с чего начать.",
                    style = MaterialTheme.typography.labelMedium,
                    color = colors.muted,
                )
            }
        }
        Surface(
            modifier = Modifier.align(Alignment.TopEnd).padding(top = 14.dp, end = 4.dp),
            shape = RoundedCornerShape(Radii.pill),
            color = colors.surface,
            border = BorderStroke(1.dp, colors.outlineVariant),
            shadowElevation = 2.dp,
        ) {
            Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Functions, null, tint = colors.primary, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
                Text("x² − 5x + 6 = 0", style = MaterialTheme.typography.labelMedium, color = colors.onSurface)
            }
        }
        Surface(
            modifier = Modifier.align(Alignment.BottomStart).padding(bottom = 12.dp, start = 6.dp),
            shape = RoundedCornerShape(Radii.pill),
            color = colors.accentContainer,
        ) {
            Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Schedule, null, tint = colors.onAccentContainer, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
                Text("до 10 вопросов · 15 минут", style = MaterialTheme.typography.labelMedium, color = colors.onAccentContainer)
            }
        }
    }
}

@Composable
private fun ArtBar(label: String, value: Float, color: androidx.compose.ui.graphics.Color) {
    val colors = ExamTheme.colors
    Column {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(label, style = MaterialTheme.typography.labelMedium, color = colors.onSurfaceVariant, modifier = Modifier.weight(1f))
            Text("${(value * 100).toInt()}%", style = MaterialTheme.typography.labelSmall, color = colors.muted)
        }
        Spacer(Modifier.height(4.dp))
        EtLinearProgress(progress = value, color = color, height = 5.dp)
    }
}

@Composable
private fun TutorArt() {
    val colors = ExamTheme.colors
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        MiniCard(Modifier.width(300.dp)) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    ExamMark(size = 26.dp)
                    Spacer(Modifier.width(8.dp))
                    Text("Тьютор", style = MaterialTheme.typography.labelMedium, color = colors.muted)
                }
                Row(verticalAlignment = Alignment.Top) {
                    Surface(shape = RoundedCornerShape(14.dp), color = colors.surfaceVariant) {
                        Text(
                            "Чему равен дискриминант?",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onSurface,
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 9.dp),
                        )
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    Surface(shape = RoundedCornerShape(14.dp), color = colors.primaryContainer) {
                        Text(
                            "D = 25 − 24 = 1",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.onPrimaryContainer,
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 9.dp),
                        )
                    }
                }
                Row(verticalAlignment = Alignment.Top) {
                    Surface(shape = RoundedCornerShape(14.dp), color = colors.successContainer) {
                        Row(Modifier.padding(horizontal = 12.dp, vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.Check, null, tint = colors.onSuccessContainer, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("Верно! Что дальше?", style = MaterialTheme.typography.bodyMedium, color = colors.onSuccessContainer)
                        }
                    }
                }
            }
        }
        Surface(
            modifier = Modifier.align(Alignment.BottomStart).padding(bottom = 18.dp, start = 2.dp),
            shape = RoundedCornerShape(Radii.pill),
            color = colors.secondaryContainer,
        ) {
            Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Lightbulb, null, tint = colors.onSecondaryContainer, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
                Text("Подсказка — по одной", style = MaterialTheme.typography.labelMedium, color = colors.onSecondaryContainer)
            }
        }
        Surface(
            modifier = Modifier.align(Alignment.TopEnd).padding(top = 18.dp, end = 2.dp),
            shape = RoundedCornerShape(Radii.pill),
            color = colors.surface,
            border = BorderStroke(1.dp, colors.outlineVariant),
            shadowElevation = 2.dp,
        ) {
            Text(
                "«А что, если…»",
                style = MaterialTheme.typography.labelMedium,
                color = colors.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
            )
        }
    }
}

@Composable
private fun PlanArt() {
    val colors = ExamTheme.colors
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        MiniCard(Modifier.width(300.dp)) {
            Column(Modifier.padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("План на неделю", style = MaterialTheme.typography.titleSmall, color = colors.onSurface, modifier = Modifier.weight(1f))
                    PillTag("2 из 6", containerColor = colors.primaryContainer, contentColor = colors.onPrimaryContainer)
                }
                Spacer(Modifier.height(10.dp))
                EtLinearProgress(progress = 0.33f, color = colors.secondary)
                Spacer(Modifier.height(14.dp))
                PlanArtRow(1, "Повторить формулы", done = true)
                PlanArtRow(2, "Разобрать квадратные уравнения", done = false, active = true)
                PlanArtRow(3, "Потренировать № 6", done = false)
            }
        }
        Surface(
            modifier = Modifier.align(Alignment.BottomEnd).padding(bottom = 8.dp, end = 2.dp),
            shape = RoundedCornerShape(Radii.pill),
            color = colors.primaryContainer,
        ) {
            Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Schedule, null, tint = colors.onPrimaryContainer, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
                Text("45 минут в день", style = MaterialTheme.typography.labelMedium, color = colors.onPrimaryContainer)
            }
        }
    }
}

@Composable
private fun PlanArtRow(number: Int, title: String, done: Boolean, active: Boolean = false) {
    val colors = ExamTheme.colors
    Row(
        modifier = Modifier.fillMaxWidth().padding(vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            modifier = Modifier
                .size(26.dp)
                .clip(CircleShape)
                .background(
                    when {
                        done -> colors.successContainer
                        active -> colors.primary
                        else -> colors.surfaceVariant
                    },
                ),
            contentAlignment = Alignment.Center,
        ) {
            if (done) {
                Icon(Icons.Rounded.Check, null, tint = colors.onSuccessContainer, modifier = Modifier.size(14.dp))
            } else {
                Text(
                    "$number",
                    style = MaterialTheme.typography.labelMedium,
                    color = if (active) colors.onPrimary else colors.onSurfaceVariant,
                )
            }
        }
        Spacer(Modifier.width(10.dp))
        Text(
            text = title,
            style = MaterialTheme.typography.bodyMedium,
            color = if (done) colors.muted else colors.onSurface,
            fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
            modifier = Modifier.weight(1f),
        )
        if (active) {
            Spacer(Modifier.width(6.dp))
            Box(Modifier.size(7.dp).clip(CircleShape).background(colors.accent))
        }
    }
}
