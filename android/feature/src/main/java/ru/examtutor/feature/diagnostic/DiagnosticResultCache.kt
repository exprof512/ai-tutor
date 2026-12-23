package ru.examtutor.feature.diagnostic

import ru.examtutor.domain.model.DiagnosticResult
import javax.inject.Inject
import javax.inject.Singleton

/**
 * In-memory hand-off between the diagnostic session and the result screen so a freshly finished
 * diagnostic result is shown without an extra GET /diagnostics/{id}/result round-trip.
 * Survives configuration changes (singleton) and falls back to the API after process death.
 */
@Singleton
class DiagnosticResultCache @Inject constructor() {
    @Volatile
    private var result: DiagnosticResult? = null

    @Synchronized
    fun put(value: DiagnosticResult) {
        result = value
    }

    @Synchronized
    fun get(sessionId: String): DiagnosticResult? = result?.takeIf { it.sessionId == sessionId }

    @Synchronized
    fun clear() {
        result = null
    }
}
