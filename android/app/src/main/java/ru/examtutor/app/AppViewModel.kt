package ru.examtutor.app

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import ru.examtutor.data.local.SettingsStore
import ru.examtutor.data.local.TokenStore
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.ThemeMode
import ru.examtutor.domain.model.User
import ru.examtutor.domain.repository.AuthRepository
import ru.examtutor.domain.repository.UserPreferencesRepository
import ru.examtutor.feature.navigation.SplashTarget
import javax.inject.Inject

/** App-level state: theme, startup routing and the global "session expired" signal. */
@HiltViewModel
class AppViewModel @Inject constructor(
    private val authRepository: AuthRepository,
    private val preferences: UserPreferencesRepository,
    settings: SettingsStore,
    private val tokenStore: TokenStore,
) : ViewModel() {

    val themeMode: StateFlow<ThemeMode> = settings.themeModeFlow
        .stateIn(viewModelScope, SharingStarted.Eagerly, ThemeMode.SYSTEM)

    val sessionExpired: Flow<Unit> = tokenStore.expiredEvents

    private val _startup = MutableStateFlow<SplashTarget?>(null)
    val startup: StateFlow<SplashTarget?> = _startup.asStateFlow()
    private var resolving = false

    /**
     * Resolves where Splash should go. Called once by the app shell.
     * Network errors on `me()` fall back to Auth (the user can retry by logging in).
     */
    fun resolveStartup() {
        if (resolving || _startup.value != null) return
        resolving = true
        viewModelScope.launch {
            val token = runCatching { tokenStore.current() }.getOrNull()
            val seenOnboarding = runCatching { preferences.isOnboardingSeen() }.getOrDefault(true)
            if (token == null) {
                _startup.value = if (seenOnboarding) SplashTarget.AUTH else SplashTarget.ONBOARDING
                return@launch
            }
            when (val result = authRepository.me()) {
                is AppResult.Success -> {
                    val user = result.data
                    _startup.value = when {
                        user.isParent -> SplashTarget.PARENT_HOME
                        user.profile?.onboardingCompleted == true -> SplashTarget.HOME
                        seenOnboarding -> SplashTarget.EXAM_SELECT
                        else -> SplashTarget.ONBOARDING
                    }
                }
                is AppResult.Failure -> {
                    val error = result.error
                    val unauthorized = error is AppError.Unauthorized ||
                        (error is AppError.Api && error.code in setOf("unauthorized", "invalid_refresh_token"))
                    if (unauthorized) {
                        runCatching { tokenStore.clear() }
                    }
                    _startup.value = if (seenOnboarding) SplashTarget.AUTH else SplashTarget.ONBOARDING
                }
            }
        }
    }

    /** Where to go after successful login/registration. */
    fun targetAfterAuth(user: User): SplashTarget =
        when {
            user.isParent -> SplashTarget.PARENT_HOME
            user.profile?.onboardingCompleted == true -> SplashTarget.HOME
            else -> SplashTarget.EXAM_SELECT
        }
}
