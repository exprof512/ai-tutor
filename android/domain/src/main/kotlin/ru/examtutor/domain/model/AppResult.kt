package ru.examtutor.domain.model

/**
 * Result of any repository / use-case call. Repositories never throw for expected failures:
 * HTTP, network and serialization errors are mapped to [AppError].
 */
sealed interface AppResult<out T> {
    data class Success<T>(val data: T) : AppResult<T>
    data class Failure(val error: AppError) : AppResult<Nothing>

    val isSuccess: Boolean get() = this is Success
    fun getOrNull(): T? = (this as? Success)?.data
    fun errorOrNull(): AppError? = (this as? Failure)?.error
}

inline fun <T, R> AppResult<T>.map(transform: (T) -> R): AppResult<R> = when (this) {
    is AppResult.Success -> AppResult.Success(transform(data))
    is AppResult.Failure -> this
}

inline fun <T> AppResult<T>.onSuccess(action: (T) -> Unit): AppResult<T> {
    if (this is AppResult.Success) action(data)
    return this
}

inline fun <T> AppResult<T>.onFailure(action: (AppError) -> Unit): AppResult<T> {
    if (this is AppResult.Failure) action(error)
    return this
}

data class FieldIssue(
    val field: String,
    val message: String,
)

/**
 * User-facing failure model. [userMessage] is always a safe Russian sentence that can be shown
 * in the UI; sensitive server details are never surfaced.
 */
sealed interface AppError {
    val userMessage: String
    val isNetwork: Boolean get() = false

    /**
     * Server responded with the standard error envelope: `{"error":{"code","message","details"}}`.
     */
    data class Api(
        val code: String,
        val httpStatus: Int,
        val serverMessage: String? = null,
        val details: List<FieldIssue> = emptyList(),
        val retryAfterSeconds: Int? = null,
    ) : AppError {
        // Prefer our curated Russian copy for well-known codes; fall back to the server's
        // message for codes this client does not know yet.
        override val userMessage: String
            get() = ErrorMessages.known(code)
                ?: serverMessage?.takeIf { it.isNotBlank() }
                ?: ErrorMessages.forCode(code, httpStatus)
    }

    data class Network(val detail: String? = null) : AppError {
        override val userMessage: String get() = ErrorMessages.NETWORK
        override val isNetwork: Boolean get() = true
    }

    data class Timeout(val detail: String? = null) : AppError {
        override val userMessage: String get() = ErrorMessages.TIMEOUT
        override val isNetwork: Boolean get() = true
    }

    data class Unexpected(val detail: String? = null) : AppError {
        override val userMessage: String get() = ErrorMessages.UNEXPECTED
    }

    /** Local tokens are gone / refresh failed and were cleared. */
    data object Unauthorized : AppError {
        override val userMessage: String get() = ErrorMessages.SESSION_EXPIRED
    }
}

val AppError.isUnauthorized: Boolean
    get() = this is AppError.Unauthorized ||
        (this is AppError.Api && (code == "unauthorized" || code == "invalid_refresh_token"))

/** Field-level issues from a validation error; field names keep the server's `body.` prefix. */
fun AppError.fieldIssues(): List<FieldIssue> = (this as? AppError.Api)?.details.orEmpty()

object ErrorMessages {
    const val NETWORK = "Нет подключения к интернету. Проверь соединение и попробуй снова."
    const val TIMEOUT = "Сервер отвечает слишком долго. Попробуй ещё раз."
    const val UNEXPECTED = "Что-то пошло не так. Попробуй ещё раз."
    const val SESSION_EXPIRED = "Сессия истекла. Войди в аккаунт снова."

    /** Curated copy for codes defined in docs/API.md; `null` for unknown codes. */
    fun known(code: String?): String? = when (code) {
        "invalid_credentials" -> "Неверный email или пароль. Проверь данные и попробуй снова."
        "email_already_registered" -> "Этот email уже зарегистрирован. Войди в аккаунт или укажи другой email."
        "unauthorized", "invalid_refresh_token" -> SESSION_EXPIRED
        "validation_error" -> "Проверь правильность заполнения полей."
        "bad_request" -> "Некорректный запрос. Проверь данные и попробуй снова."
        "forbidden" -> "Нет доступа к этим данным."
        "not_found", "task_not_found", "topic_not_found", "diagnostic_not_found", "tutor_session_not_found" ->
            "Не удалось найти нужные данные. Возможно, они были удалены."
        "plan_not_found" -> "План появится после диагностики."
        "profile_required" -> "Сначала заполни профиль и цель подготовки."
        "diagnostic_not_completed" -> "Диагностика ещё не завершена."
        "diagnostic_already_completed" -> "Эта диагностика уже завершена."
        "diagnostic_expired" -> "Время диагностики истекло. Подводим итоги."
        "diagnostic_wrong_task" -> "Вопрос уже сменился. Загружаем актуальный."
        "tutor_session_closed" -> "Сессия уже завершена."
        "nothing_to_rewind" -> "Откатывать нечего — это начало диалога."
        "hint_limit_reached" -> "Лимит подсказок в этом режиме исчерпан."
        "explain_limit_reached" -> "Объяснение в этом режиме уже использовано."
        "exam_mode_no_tutor" -> "В режиме экзамена AI-тьютор недоступен."
        "rate_limited" -> "Слишком много запросов. Подожди немного и попробуй снова."
        "payload_too_large" -> "Сообщение слишком длинное. Сократи его и попробуй снова."
        "ai_not_configured" -> "AI-тьютор пока не подключён на сервере. Попробуй позже."
        "ai_unavailable" -> "AI-тьютор временно недоступен. Попробуй ещё раз через минуту."
        "ai_invalid_response" -> "Тьютор не смог сформировать ответ. Попробуй повторить или переформулировать."
        "internal_error" -> "На сервере произошла ошибка. Попробуй ещё раз чуть позже."
        else -> null
    }

    fun forCode(code: String?, httpStatus: Int = 0): String = known(code) ?: when (httpStatus) {
        401 -> SESSION_EXPIRED
        403 -> "Нет доступа к этим данным."
        404 -> "Не удалось найти нужные данные."
        429 -> "Слишком много запросов. Подожди немного и попробуй снова."
        in 500..599 -> "Сервер временно недоступен. Попробуй ещё раз чуть позже."
        else -> "Не удалось выполнить запрос. Попробуй ещё раз."
    }
}
