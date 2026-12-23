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
import androidx.compose.material.icons.rounded.Functions
import androidx.compose.material.icons.rounded.MenuBook
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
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
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.PillTag
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ExamType
import ru.examtutor.domain.model.Subject
import ru.examtutor.domain.repository.CatalogRepository
import ru.examtutor.feature.components.AppErrorView
import javax.inject.Inject

data class SubjectState(
    val loading: Boolean = true,
    val subjects: List<Subject> = emptyList(),
    val selectedCode: String? = null,
    val error: AppError? = null,
)

@HiltViewModel
class SubjectViewModel @Inject constructor(
    private val catalogRepository: CatalogRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    val examType: ExamType = ExamType.fromApi(savedStateHandle.get<String>("exam")) ?: ExamType.OGE

    private val _state = MutableStateFlow(SubjectState())
    val state: StateFlow<SubjectState> = _state.asStateFlow()

    init { load() }

    fun load() {
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            when (val result = catalogRepository.subjects()) {
                is AppResult.Success -> _state.update { current ->
                    val available = result.data.filter { it.code == "math" || it.exams.any { exam -> exam.examType == examType } }
                    current.copy(
                        loading = false,
                        subjects = available,
                        selectedCode = current.selectedCode ?: available.firstOrNull()?.code,
                        error = null,
                    )
                }
                is AppResult.Failure -> _state.update { it.copy(loading = false, error = result.error) }
            }
        }
    }

    fun select(code: String) {
        if (_state.value.subjects.any { it.code == code }) {
            _state.update { it.copy(selectedCode = code) }
        }
    }
}

private data class SoonSubject(val code: String, val name: String, val description: String)

private val soonSubjects = listOf(
    SoonSubject("russian", "Русский язык", "Сочинение, тестовая часть и орфография."),
    SoonSubject("physics", "Физика", "Механика, электродинамика и задачи."),
    SoonSubject("informatics", "Информатика", "Алгоритмы, программирование и логика."),
)

@Composable
fun SubjectSelectScreen(onBack: () -> Unit, onContinue: (ExamType) -> Unit) {
    val vm: SubjectViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .windowInsetsPadding(WindowInsets.systemBars),
    ) {
        EtTopBar(title = "Шаг 2 из 3", onBack = onBack)
        Column(
            modifier = Modifier
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = Space.x4),
        ) {
            Spacer(Modifier.height(Space.x2))
            Text(
                text = "Что будем изучать?",
                style = MaterialTheme.typography.headlineLarge,
                color = colors.onSurface,
            )
            Spacer(Modifier.height(Space.x2))
            Text(
                text = "Начнём с математики: она нужна и на ОГЭ, и на ЕГЭ профиль. Остальные предметы добавим позже.",
                style = MaterialTheme.typography.bodyLarge,
                color = colors.onSurfaceVariant,
            )
            Spacer(Modifier.height(Space.x5))

            when {
                state.loading -> SkeletonCardList(count = 2, showHeader = false, modifier = Modifier.padding(horizontal = 0.dp))
                state.error != null -> AppErrorView(
                    error = state.error!!,
                    onRetry = vm::load,
                    title = "Не удалось загрузить предметы",
                    modifier = Modifier.fillMaxWidth(),
                )
                else -> {
                    state.subjects.forEach { subject ->
                        SubjectCard(
                            subject = subject,
                            selected = state.selectedCode == subject.code,
                            onClick = { vm.select(subject.code) },
                        )
                        Spacer(Modifier.height(Space.x3))
                    }
                }
            }

            Spacer(Modifier.height(Space.x4))
            Text(
                text = "СКОРО",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
                letterSpacing = (0.8).sp,
            )
            Spacer(Modifier.height(Space.x2))
            soonSubjects.forEach { soon ->
                SoonSubjectCard(soon)
                Spacer(Modifier.height(Space.x2))
            }
            Spacer(Modifier.height(Space.x4))
            Text(
                text = "Мы уже готовим материалы по другим предметам. Пока математика — единственный доступный выбор.",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
            Spacer(Modifier.height(Space.x6))
        }
        Surface(color = colors.bg, modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.padding(horizontal = Space.x4, vertical = Space.x3)) {
                PrimaryButton(
                    text = "Продолжить",
                    onClick = { onContinue(vm.examType) },
                    enabled = state.selectedCode != null && !state.loading,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }
}

@Composable
private fun SubjectCard(subject: Subject, selected: Boolean, onClick: () -> Unit) {
    val colors = ExamTheme.colors
    Surface(
        selected = selected,
        onClick = onClick,
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = if (selected) colors.primaryContainer else colors.surface,
        contentColor = if (selected) colors.onPrimaryContainer else colors.onSurface,
        border = BorderStroke(if (selected) 2.dp else 1.dp, if (selected) colors.primary else colors.outlineVariant),
    ) {
        Row(
            modifier = Modifier.padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(52.dp)
                    .clip(RoundedCornerShape(16.dp))
                    .background(if (selected) colors.primary else colors.primaryContainer),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = Icons.Rounded.Functions,
                    contentDescription = null,
                    tint = if (selected) colors.onPrimary else colors.onPrimaryContainer,
                    modifier = Modifier.size(26.dp),
                )
            }
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(subject.name, style = MaterialTheme.typography.titleMedium, color = if (selected) colors.onPrimaryContainer else colors.onSurface)
                    Spacer(Modifier.width(8.dp))
                    PillTag(
                        text = "Доступно",
                        containerColor = if (selected) colors.onPrimary.copy(alpha = 0.14f) else colors.secondaryContainer,
                        contentColor = if (selected) colors.onPrimaryContainer else colors.onSecondaryContainer,
                    )
                }
                Spacer(Modifier.height(4.dp))
                Text(
                    text = subject.description.ifBlank { "Алгебра, геометрия, вероятность и статистика" },
                    style = MaterialTheme.typography.bodyMedium,
                    color = if (selected) colors.onPrimaryContainer.copy(alpha = 0.85f) else colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    text = "ОГЭ и ЕГЭ профиль · 2027",
                    style = MaterialTheme.typography.labelMedium,
                    color = if (selected) colors.onPrimaryContainer else colors.muted,
                )
            }
            Spacer(Modifier.width(8.dp))
            Box(
                modifier = Modifier
                    .size(26.dp)
                    .clip(CircleShape)
                    .background(if (selected) colors.primary else colors.surfaceVariant),
                contentAlignment = Alignment.Center,
            ) {
                if (selected) {
                    Icon(Icons.Rounded.Check, contentDescription = "Выбрано", tint = colors.onPrimary, modifier = Modifier.size(16.dp))
                }
            }
        }
    }
}

@Composable
private fun SoonSubjectCard(subject: SoonSubject) {
    val colors = ExamTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = colors.surfaceVariant.copy(alpha = 0.55f),
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(40.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(colors.surfaceVariant),
                contentAlignment = Alignment.Center,
            ) {
                Icon(Icons.Rounded.MenuBook, contentDescription = null, tint = colors.muted, modifier = Modifier.size(20.dp))
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(subject.name, style = MaterialTheme.typography.titleSmall, color = colors.onSurfaceVariant)
                Text(subject.description, style = MaterialTheme.typography.bodySmall, color = colors.muted)
            }
            Spacer(Modifier.width(8.dp))
            PillTag("Скоро", containerColor = colors.surfaceHigh, contentColor = colors.onSurfaceVariant)
        }
    }
}
