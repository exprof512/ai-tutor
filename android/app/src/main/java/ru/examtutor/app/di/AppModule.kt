package ru.examtutor.app.di

import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Interceptor
import okhttp3.logging.HttpLoggingInterceptor
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory
import ru.examtutor.app.BuildConfig
import ru.examtutor.data.local.TokenStorage
import ru.examtutor.data.remote.AuthApi
import ru.examtutor.data.remote.AuthInterceptor
import ru.examtutor.data.remote.ExamTutorApi
import ru.examtutor.data.remote.ServerNotConfiguredException
import ru.examtutor.data.remote.TokenAuthenticator
import java.util.concurrent.TimeUnit
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object AppModule {

    @Provides
    @Singleton
    fun provideJson(): Json = Json {
        ignoreUnknownKeys = true
        explicitNulls = false
        coerceInputValues = true
        encodeDefaults = true
        isLenient = true
    }

    /** Plain client for `/auth/refresh`: no auth interceptor, no authenticator → no refresh loops. */
    @Provides
    @Singleton
    fun provideAuthApi(json: Json): AuthApi {
        val client = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .addInterceptor(apiBaseUrlGuard())
            .build()
        return Retrofit.Builder()
            .baseUrl(baseUrl())
            .client(client)
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build()
            .create(AuthApi::class.java)
    }

    @Provides
    @Singleton
    fun provideOkHttpClient(
        tokenStorage: TokenStorage,
        authenticator: TokenAuthenticator,
    ): OkHttpClient {
        val builder = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(75, TimeUnit.SECONDS) // AI tutor calls can take a while
            .writeTimeout(30, TimeUnit.SECONDS)
            .callTimeout(100, TimeUnit.SECONDS)
            .retryOnConnectionFailure(true)
            .addInterceptor(apiBaseUrlGuard())
            .addInterceptor(AuthInterceptor(tokenStorage))
            .authenticator(authenticator)
        if (BuildConfig.DEBUG) {
            // BASIC: request/response lines only — never headers, tokens or bodies.
            val logging = HttpLoggingInterceptor().apply {
                level = HttpLoggingInterceptor.Level.BASIC
                redactHeader("Authorization")
            }
            builder.addInterceptor(logging)
        }
        return builder.build()
    }

    @Provides
    @Singleton
    fun provideApi(client: OkHttpClient, json: Json): ExamTutorApi =
        Retrofit.Builder()
            .baseUrl(baseUrl())
            .client(client)
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build()
            .create(ExamTutorApi::class.java)

    private fun baseUrl(): String {
        val raw = BuildConfig.API_BASE_URL
        if (raw.isBlank()) return "https://localhost/"
        return if (raw.endsWith("/")) raw else "$raw/"
    }

    /** Не даёт release-сборке без домена уйти в сеть и показывает понятную ошибку. */
    private fun apiBaseUrlGuard(): Interceptor = Interceptor { chain ->
        if (BuildConfig.API_BASE_URL.isBlank()) throw ServerNotConfiguredException()
        chain.proceed(chain.request())
    }
}
