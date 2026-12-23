package ru.examtutor.feature.auth

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Mail
import androidx.compose.material.icons.rounded.PersonOutline
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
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
import ru.examtutor.core.design.EtIconButton
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.ExamBrandRow
import ru.examtutor.core.design.ExamTextField
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.User
import ru.examtutor.domain.model.fieldIssues
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.feature.components.AppInlineError
import javax.inject.Inject

enum class AuthMode { LOGIN, REGISTER }

data class AuthState(
    val mode: AuthMode = AuthMode.LOGIN,
    val email: String = "",
    val password: String = "",
    val name: String = "",
    val role: String = "student",
    val passwordVisible: Boolean = false,
    val loading: Boolean = false,
    val formError: String? = null,
    val emailError: String? = null,
    val passwordError: String? = null,
    val nameError: String? = null,
    val authenticated: User? = null,
)

private val emailRegex = Regex("^[A-Za-z0-9._%+\\-]+@[A-Za-z0-9.\\-]+\\.[A-Za-z]{2,}$")

internal fun validateAuthEmail(email: String): String? = when {
    email.isBlank() -> "Введи email."
    email.length > 254 -> "Email слишком длинный."
    !emailRegex.matches(email) -> "Проверь формат email: например, name@example.com"
    else -> null
}

internal fun validateAuthPassword(password: String, register: Boolean): String? = when {
    password.isEmpty() -> "Введи пароль."
    register && password.length < 8 -> "Пароль должен быть не короче 8 символов."
    register && password.length > 128 -> "Пароль слишком длинный."
    register && password.none { it.isLetter() } -> "Добавь в пароль хотя бы одну букву."
    register && password.none { it.isDigit() } -> "Добавь в пароль хотя бы одну цифру."
    else -> null
}

internal fun validateAuthName(name: String): String? = when {
    name.trim().isEmpty() -> "Как к тебе обращаться?"
    name.trim().length < 2 -> "Имя должно быть не короче 2 символов."
    name.trim().length > 60 -> "Имя слишком длинное."
    else -> null
}

@HiltViewModel
class AuthViewModel @Inject constructor(
    private val authRepository: AuthRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(AuthState())
    val state: StateFlow<AuthState> = _state.asStateFlow()

    fun setMode(mode: AuthMode) {
        _state.update {
            it.copy(
                mode = mode,
                formError = null,
                emailError = null,
                passwordError = null,
                nameError = null,
            )
        }
    }

    fun onEmailChange(value: String) {
        _state.update { it.copy(email = value, emailError = null, formError = null) }
    }

    fun onPasswordChange(value: String) {
        _state.update { it.copy(password = value, passwordError = null, formError = null) }
    }

    fun onNameChange(value: String) {
        _state.update { it.copy(name = value, nameError = null, formError = null) }
    }

    fun setRole(role: String) {
        _state.update { it.copy(role = if (role == "parent") "parent" else "student", formError = null) }
    }

    fun togglePasswordVisible() {
        _state.update { it.copy(passwordVisible = !it.passwordVisible) }
    }

    fun submit() {
        val current = _state.value
        if (current.loading) return
        val register = current.mode == AuthMode.REGISTER
        val email = current.email.trim().lowercase()
        val emailError = validateAuthEmail(email)
        val passwordError = validateAuthPassword(current.password, register)
        val nameError = if (register) validateAuthName(current.name) else null
        if (emailError != null || passwordError != null || nameError != null) {
            _state.update {
                it.copy(emailError = emailError, passwordError = passwordError, nameError = nameError, formError = null)
            }
            return
        }
        _state.update {
            it.copy(
                loading = true,
                formError = null,
                emailError = null,
                passwordError = null,
                nameError = null,
            )
        }
        viewModelScope.launch {
            val result = if (register) {
                authRepository.register(email, current.password, current.name.trim(), current.role)
            } else {
                authRepository.login(email, current.password)
            }
            when (result) {
                is AppResult.Success -> _state.update { it.copy(loading = false, authenticated = result.data.user) }
                is AppResult.Failure -> {
                    val error = result.error
                    val issues = error.fieldIssues()
                    fun fieldIssue(vararg names: String): String? =
                        issues.firstOrNull { issue -> names.any { issue.field.endsWith(it) } }?.message
                    val apiCode = (error as? AppError.Api)?.code
                    val emailServerError = fieldIssue("email") ?: if (apiCode == "email_already_registered") {
                        "Этот email уже зарегистрирован. Войди в аккаунт или укажи другой."
                    } else null
                    val passwordServerError = fieldIssue("password")
                    val nameServerError = fieldIssue("display_name", "name")
                    val hasFieldIssue = emailServerError != null || passwordServerError != null || nameServerError != null
                    _state.update {
                        it.copy(
                            loading = false,
                            emailError = emailServerError,
                            passwordError = passwordServerError,
                            nameError = nameServerError,
                            formError = if (hasFieldIssue) null else error.userMessage,
                        )
                    }
                }
            }
        }
    }
}

@Composable
fun AuthScreen(onAuthenticated: (User) -> Unit) {
    val vm: AuthViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors

    LaunchedEffect(state.authenticated) {
        state.authenticated?.let(onAuthenticated)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .windowInsetsPadding(WindowInsets.systemBars.union(WindowInsets.ime))
            .verticalScroll(rememberScrollState())
            .padding(horizontal = Space.x5),
    ) {
        Spacer(Modifier.height(Space.x4))
        ExamBrandRow(markSize = 36.dp)
        Spacer(Modifier.height(Space.x8))
        Text(
            text = if (state.mode == AuthMode.LOGIN) "С возвращением" else "Начнём подготовку",
            style = MaterialTheme.typography.headlineLarge,
            color = colors.onSurface,
        )
        Spacer(Modifier.height(Space.x2))
        Text(
            text = if (state.mode == AuthMode.LOGIN) {
                "Войди, чтобы продолжить путь к экзамену."
            } else {
                "Создай аккаунт — это займёт меньше минуты."
            },
            style = MaterialTheme.typography.bodyLarge,
            color = colors.onSurfaceVariant,
        )
        Spacer(Modifier.height(Space.x5))

        Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
            FilterPill(
                text = "Вход",
                selected = state.mode == AuthMode.LOGIN,
                onClick = { vm.setMode(AuthMode.LOGIN) },
                enabled = !state.loading,
            )
            FilterPill(
                text = "Регистрация",
                selected = state.mode == AuthMode.REGISTER,
                onClick = { vm.setMode(AuthMode.REGISTER) },
                enabled = !state.loading,
            )
        }
        Spacer(Modifier.height(Space.x4))

        AnimatedVisibility(visible = state.formError != null) {
            Column {
                AppInlineError(message = state.formError.orEmpty(), modifier = Modifier.fillMaxWidth())
                Spacer(Modifier.height(Space.x3))
            }
        }

        AnimatedVisibility(visible = state.mode == AuthMode.REGISTER) {
            Column {
                Text(
                    text = "Кто ты?",
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.onSurfaceVariant,
                )
                Spacer(Modifier.height(4.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                    FilterPill(
                        text = "Я ученик",
                        selected = state.role == "student",
                        onClick = { vm.setRole("student") },
                        enabled = !state.loading,
                    )
                    FilterPill(
                        text = "Я родитель",
                        selected = state.role == "parent",
                        onClick = { vm.setRole("parent") },
                        enabled = !state.loading,
                    )
                }
                Spacer(Modifier.height(4.dp))
                Text(
                    text = if (state.role == "parent") {
                        "Родитель не проходит диагностику и план. Он сможет видеть прогресс ребёнка только после того, как тот подтвердит привязку."
                    } else {
                        "Ученику доступны диагностика, план, тьютор и история занятий."
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.muted,
                )
                Spacer(Modifier.height(Space.x3))
                ExamTextField(
                    value = state.name,
                    onValueChange = vm::onNameChange,
                    label = if (state.role == "parent") "Как к тебе обращаться?" else "Как тебя зовут?",
                    placeholder = "Имя",
                    error = state.nameError,
                    enabled = !state.loading,
                    leadingIcon = Icons.Rounded.PersonOutline,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Text, imeAction = ImeAction.Next),
                )
                Spacer(Modifier.height(Space.x2))
            }
        }

        ExamTextField(
            value = state.email,
            onValueChange = vm::onEmailChange,
            label = "Email",
            placeholder = "name@example.com",
            error = state.emailError,
            enabled = !state.loading,
            leadingIcon = Icons.Rounded.Mail,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email, imeAction = ImeAction.Next),
        )
        Spacer(Modifier.height(Space.x2))

        ExamTextField(
            value = state.password,
            onValueChange = vm::onPasswordChange,
            label = "Пароль",
            placeholder = if (state.mode == AuthMode.REGISTER) "Минимум 8 символов, буква и цифра" else "Твой пароль",
            error = state.passwordError,
            enabled = !state.loading,
            leadingIcon = Icons.Rounded.Lock,
            visualTransformation = if (state.passwordVisible) VisualTransformation.None else PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.Password,
                imeAction = ImeAction.Done,
            ),
            keyboardActions = KeyboardActions(onDone = { vm.submit() }),
            trailingIcon = {
                EtIconButton(
                    icon = if (state.passwordVisible) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                    contentDescription = if (state.passwordVisible) "Скрыть пароль" else "Показать пароль",
                    onClick = vm::togglePasswordVisible,
                    tint = colors.onSurfaceVariant,
                )
            },
        )
        Spacer(Modifier.height(Space.x5))

        PrimaryButton(
            text = if (state.mode == AuthMode.LOGIN) "Войти" else "Создать аккаунт",
            onClick = vm::submit,
            loading = state.loading,
            modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(Space.x4))
        Row(verticalAlignment = Alignment.Top) {
            Icon(
                imageVector = Icons.Rounded.Lock,
                contentDescription = null,
                tint = colors.muted,
                modifier = Modifier.size(14.dp).padding(top = 2.dp),
            )
            Spacer(Modifier.width(6.dp))
            Text(
                text = if (state.mode == AuthMode.LOGIN) {
                    "Твой прогресс и план привязаны к аккаунту. Пароль хранится только в зашифрованном виде."
                } else {
                    "Мы храним только email, имя и учебный прогресс. Пароль хранится в зашифрованном виде. Никаких ФИО, школы и телефона."
                },
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
        Spacer(Modifier.height(Space.x4))
        EtTextButton(
            text = if (state.mode == AuthMode.LOGIN) "Впервые здесь? Создать аккаунт" else "Уже есть аккаунт? Войти",
            onClick = { vm.setMode(if (state.mode == AuthMode.LOGIN) AuthMode.REGISTER else AuthMode.LOGIN) },
            enabled = !state.loading,
            modifier = Modifier.align(Alignment.CenterHorizontally),
        )
        Spacer(Modifier.height(Space.x6))
    }
}
