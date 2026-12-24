plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.hilt)
    alias(libs.plugins.ksp)
}

// Единый параметр адреса API для всех вариантов:
//   -Pexamtutor.apiBaseUrl=https://api.example.ru/api/v1/  или  EXAMTUTOR_API_BASE_URL
// В release допускается только HTTPS. Пустой URL в release — «конфигурация
// ожидает домен»: сборка проходит, приложение показывает понятную ошибку
// «Сервер не настроен» и не обращается к сети (см. AppModule).
val configuredApiBaseUrl: String =
    ((project.findProperty("examtutor.apiBaseUrl") as String?) ?: System.getenv("EXAMTUTOR_API_BASE_URL") ?: "")
        .trim()

fun apiUrlForVariant(default: String = ""): String {
    val value = configuredApiBaseUrl.ifEmpty { default }
    if (value.isNotEmpty() && !value.endsWith("/")) return "$value/"
    return value
}

fun quoted(value: String): String = "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

val releaseStoreFile: String? =
    System.getenv("EXAMTUTOR_RELEASE_STORE_FILE")
        ?: (project.findProperty("examtutor.release.storeFile") as String?)
val releaseStorePassword: String? =
    System.getenv("EXAMTUTOR_RELEASE_STORE_PASSWORD")
        ?: (project.findProperty("examtutor.release.storePassword") as String?)
val releaseKeyAlias: String? =
    System.getenv("EXAMTUTOR_RELEASE_KEY_ALIAS")
        ?: (project.findProperty("examtutor.release.keyAlias") as String?)
val releaseKeyPassword: String? =
    System.getenv("EXAMTUTOR_RELEASE_KEY_PASSWORD")
        ?: (project.findProperty("examtutor.release.keyPassword") as String?)
val releaseSigningReady: Boolean =
    !releaseStoreFile.isNullOrBlank() && file(releaseStoreFile).isFile &&
        !releaseStorePassword.isNullOrEmpty() && !releaseKeyAlias.isNullOrBlank() &&
        !releaseKeyPassword.isNullOrEmpty()

android {
    namespace = "ru.examtutor.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "ru.examtutor.app"
        minSdk = 26
        targetSdk = 35
        // Release 1.0.0. versionCode выше всех внутренних сборок (ранее 1).
        versionCode = 10000
        versionName = "1.0.0"
    }

    signingConfigs {
        getByName("debug") {
            // Project-local debug key. C:\Users\<user>\.android is read-only in the
            // DSH lab sandbox; debug signing is not a distribution secret.
            storeFile = rootProject.file("debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
        if (releaseSigningReady) {
            create("release") {
                // Секреты приходят из переменных окружения / ~/.gradle/gradle.properties,
                // НЕ из репозитория. См. docs/STORE_PUBLICATION.md и scripts/release/.
                storeFile = file(releaseStoreFile!!)
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("debug")
            buildConfigField(
                "String",
                "API_BASE_URL",
                quoted(apiUrlForVariant("http://10.0.2.2:8000/api/v1/")),
            )
        }
        // Внутренняя staging-сборка: только для теста на ВМ по HTTP-IP,
        // подписывается debug-ключом и НЕ предназначена для магазинов.
        create("staging") {
            initWith(getByName("debug"))
            applicationIdSuffix = ".staging"
            versionNameSuffix = "-staging"
            signingConfig = signingConfigs.getByName("debug")
            matchingFallbacks += listOf("debug")
            buildConfigField(
                "String",
                "API_BASE_URL",
                quoted(apiUrlForVariant("http://185.37.228.128/api/v1/")),
            )
        }
        release {
            isMinifyEnabled = false
            isDebuggable = false
            if (releaseSigningReady) {
                signingConfig = signingConfigs.getByName("release")
            }
            // Release: никакого HTTP. URL обязателен для публикуемой сборки;
            // пустой URL допустим только как «configuration pending» build-check.
            if (configuredApiBaseUrl.isEmpty()) {
                logger.warn(
                    "exam-tutor: release собран без API_BASE_URL — это НЕ публикуемый артефакт; " +
                        "укажите -Pexamtutor.apiBaseUrl=https://<домен>/api/v1/ после покупки домена.",
                )
            }
            buildConfigField("String", "API_BASE_URL", quoted(apiUrlForVariant("")))
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

// HTTPS-проверка только для задач release-варианта: staging/debug по HTTP-IP
// внутреннего стенда должны собираться с тем же -Pexamtutor.apiBaseUrl.
gradle.taskGraph.whenReady {
    val includesRelease = allTasks.any { it.name.contains("Release") }
    if (includesRelease && configuredApiBaseUrl.isNotEmpty() && !configuredApiBaseUrl.startsWith("https://")) {
        throw GradleException(
            "Release API_BASE_URL должен начинаться с https:// (получено: $configuredApiBaseUrl).",
        )
    }
}

dependencies {
    implementation(project(":feature"))
    implementation(project(":data"))
    implementation(project(":domain"))
    implementation(project(":core"))

    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.navigation.compose)

    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.graphics)
    implementation(libs.compose.foundation)
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    implementation(libs.compose.ui.tooling.preview)
    debugImplementation(libs.compose.ui.tooling)
    debugImplementation(libs.compose.ui.test.manifest)

    implementation(libs.retrofit)
    implementation(libs.retrofit.kotlinx.serialization)
    implementation(libs.okhttp)
    implementation(libs.okhttp.logging)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)

    implementation(libs.hilt.android)
    implementation(libs.hilt.navigation.compose)
    ksp(libs.hilt.compiler)
}
