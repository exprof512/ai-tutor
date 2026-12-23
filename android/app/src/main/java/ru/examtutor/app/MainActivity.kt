package ru.examtutor.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import dagger.hilt.android.AndroidEntryPoint
import ru.examtutor.core.design.ExamTutorTheme
import ru.examtutor.domain.model.ThemeMode
import ru.examtutor.feature.auth.AuthScreen
import ru.examtutor.feature.billing.BillingScreen
import ru.examtutor.feature.catalog.CatalogScreen
import ru.examtutor.feature.components.ParentScaffold
import ru.examtutor.feature.diagnostic.DiagnosticIntroScreen
import ru.examtutor.feature.diagnostic.DiagnosticResultScreen
import ru.examtutor.feature.diagnostic.DiagnosticSessionScreen
import ru.examtutor.feature.home.HomeScreen
import ru.examtutor.feature.history.HistoryDetailScreen
import ru.examtutor.feature.history.HistoryScreen
import ru.examtutor.feature.mistakes.MistakesScreen
import ru.examtutor.feature.navigation.AppRoutes
import ru.examtutor.feature.navigation.MainTab
import ru.examtutor.feature.navigation.ParentTab
import ru.examtutor.feature.navigation.SplashTarget
import ru.examtutor.feature.onboarding.ExamSelectScreen
import ru.examtutor.feature.onboarding.GoalSetupScreen
import ru.examtutor.feature.onboarding.OnboardingScreen
import ru.examtutor.feature.onboarding.SubjectSelectScreen
import ru.examtutor.feature.parent.ChildDetailScreen
import ru.examtutor.feature.parent.ParentHomeScreen
import ru.examtutor.feature.parent.ParentProfileScreen
import ru.examtutor.feature.plan.PlanScreen
import ru.examtutor.feature.profile.ProfileScreen
import ru.examtutor.feature.progress.ProgressScreen
import ru.examtutor.feature.splash.SplashScreen
import ru.examtutor.feature.support.NewTicketScreen
import ru.examtutor.feature.support.SupportScreen
import ru.examtutor.feature.support.TicketDetailScreen
import ru.examtutor.feature.task.TaskScreen
import ru.examtutor.feature.tutor.TutorScreen

@AndroidEntryPoint
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { ExamTutorRoot() }
    }
}

@Composable
private fun ExamTutorRoot(viewModel: AppViewModel = hiltViewModel()) {
    val themeMode by viewModel.themeMode.collectAsStateWithLifecycle()
    val systemDark = isSystemInDarkTheme()
    val darkTheme = when (themeMode) {
        ThemeMode.DARK -> true
        ThemeMode.LIGHT -> false
        ThemeMode.SYSTEM -> systemDark
    }
    ExamTutorTheme(darkTheme = darkTheme) {
        Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) {
            ExamTutorNavigation(viewModel)
        }
    }
}

@Composable
private fun ExamTutorNavigation(viewModel: AppViewModel) {
    val nav = rememberNavController()
    val startup by viewModel.startup.collectAsStateWithLifecycle()

    fun resetTo(route: String) {
        nav.navigate(route) {
            popUpTo(nav.graph.id) { inclusive = true }
            launchSingleTop = true
        }
    }

    fun openTab(tab: MainTab) {
        resetTo(AppRoutes.HOME)
        if (tab != MainTab.HOME) {
            nav.navigate(tab.route) { launchSingleTop = true }
        }
    }

    fun openRootTab(tab: MainTab) {
        openTab(tab)
    }

    fun openParentTab(tab: ParentTab) {
        resetTo(AppRoutes.PARENT_HOME)
        if (tab != ParentTab.CHILDREN) {
            nav.navigate(tab.route) { launchSingleTop = true }
        }
    }

    LaunchedEffect(Unit) {
        viewModel.resolveStartup()
    }

    // Refresh failure / revoked session: clear the back stack and return to Auth.
    LaunchedEffect(Unit) {
        viewModel.sessionExpired.collect {
            resetTo(AppRoutes.AUTH)
        }
    }

    NavHost(
        navController = nav,
        startDestination = AppRoutes.SPLASH,
    ) {
        composable(AppRoutes.SPLASH) {
            SplashScreen(
                target = startup,
                onNavigate = { target ->
                    val route = when (target) {
                        SplashTarget.ONBOARDING -> AppRoutes.ONBOARDING
                        SplashTarget.AUTH -> AppRoutes.AUTH
                        SplashTarget.EXAM_SELECT -> AppRoutes.EXAM_SELECT
                        SplashTarget.HOME -> AppRoutes.HOME
                        SplashTarget.PARENT_HOME -> AppRoutes.PARENT_HOME
                    }
                    resetTo(route)
                },
            )
        }

        composable(AppRoutes.ONBOARDING) {
            OnboardingScreen(onFinished = { resetTo(AppRoutes.AUTH) })
        }

        composable(AppRoutes.AUTH) {
            AuthScreen(
                onAuthenticated = { user ->
                    when (viewModel.targetAfterAuth(user)) {
                        SplashTarget.EXAM_SELECT -> resetTo(AppRoutes.EXAM_SELECT)
                        SplashTarget.PARENT_HOME -> resetTo(AppRoutes.PARENT_HOME)
                        else -> resetTo(AppRoutes.HOME)
                    }
                },
            )
        }

        composable(AppRoutes.EXAM_SELECT) {
            ExamSelectScreen(
                onContinue = { exam ->
                    nav.navigate(AppRoutes.subjectSelect(exam.apiValue))
                },
            )
        }

        composable(
            route = AppRoutes.SUBJECT_SELECT,
            arguments = listOf(navArgument("exam") { type = NavType.StringType; defaultValue = "oge" }),
        ) { entry ->
            val exam = ru.examtutor.domain.model.ExamType.fromApi(entry.arguments?.getString("exam"))
                ?: ru.examtutor.domain.model.ExamType.OGE
            SubjectSelectScreen(
                onBack = { nav.popBackStack() },
                onContinue = { selected ->
                    nav.navigate(AppRoutes.goalSetup(selected.apiValue))
                },
            )
        }

        composable(
            route = AppRoutes.GOAL_SETUP,
            arguments = listOf(
                navArgument("exam") { type = NavType.StringType; defaultValue = "oge" },
                navArgument("edit") { type = NavType.StringType; defaultValue = "false" },
            ),
        ) { entry ->
            val edit = entry.arguments?.getString("edit") == "true"
            GoalSetupScreen(
                onBack = { nav.popBackStack() },
                onSaved = {
                    if (edit) {
                        nav.popBackStack()
                    } else {
                        resetTo(AppRoutes.DIAGNOSTIC_INTRO)
                    }
                },
            )
        }

        composable(AppRoutes.DIAGNOSTIC_INTRO) {
            DiagnosticIntroScreen(
                onBack = { resetTo(AppRoutes.HOME) },
                onSkip = { resetTo(AppRoutes.HOME) },
                onStarted = { sessionId -> nav.navigate(AppRoutes.diagnosticSession(sessionId)) },
                onOpenResult = { sessionId -> nav.navigate(AppRoutes.diagnosticResult(sessionId)) },
                onOpenGoal = { exam -> nav.navigate(AppRoutes.goalSetup(exam.apiValue, edit = true)) },
                onOpenBilling = { nav.navigate(AppRoutes.BILLING) },
            )
        }

        composable(
            route = AppRoutes.DIAGNOSTIC_SESSION,
            arguments = listOf(navArgument("sessionId") { type = NavType.StringType }),
        ) { entry ->
            val sessionId = entry.arguments?.getString("sessionId").orEmpty()
            DiagnosticSessionScreen(
                onExit = { resetTo(AppRoutes.HOME) },
                onFinished = { finishedId ->
                    nav.popBackStack()
                    nav.navigate(AppRoutes.diagnosticResult(finishedId))
                },
                onHome = { resetTo(AppRoutes.HOME) },
            )
        }

        composable(
            route = AppRoutes.DIAGNOSTIC_RESULT,
            arguments = listOf(navArgument("sessionId") { type = NavType.StringType }),
        ) { entry ->
            val sessionId = entry.arguments?.getString("sessionId").orEmpty()
            DiagnosticResultScreen(
                onHome = { resetTo(AppRoutes.HOME) },
                onOpenPlan = { openRootTab(MainTab.PLAN) },
                onOpenCatalog = { openRootTab(MainTab.CATALOG) },
                onContinueDiagnostic = { id -> nav.navigate(AppRoutes.diagnosticSession(id)) },
            )
        }

        composable(AppRoutes.HOME) {
            HomeScreen(
                onTab = { openRootTab(it) },
                onOpenTask = { taskId -> nav.navigate(AppRoutes.task(taskId)) },
                onOpenTutor = { sessionId -> nav.navigate(AppRoutes.tutor(sessionId)) },
                onOpenDiagnostic = { sessionId ->
                    if (sessionId != null) {
                        nav.navigate(AppRoutes.diagnosticSession(sessionId))
                    } else {
                        nav.navigate(AppRoutes.DIAGNOSTIC_INTRO)
                    }
                },
                onOpenPlan = { openRootTab(MainTab.PLAN) },
                onOpenExamSetup = { resetTo(AppRoutes.EXAM_SELECT) },
            )
        }

        composable(AppRoutes.PLAN) {
            PlanScreen(
                onTab = { openRootTab(it) },
                onOpenTask = { taskId -> nav.navigate(AppRoutes.task(taskId)) },
                onOpenDiagnostic = { nav.navigate(AppRoutes.DIAGNOSTIC_INTRO) },
            )
        }

        composable(AppRoutes.CATALOG) {
            CatalogScreen(
                onTab = { openRootTab(it) },
                onOpenTask = { taskId -> nav.navigate(AppRoutes.task(taskId)) },
            )
        }

        composable(AppRoutes.PROGRESS) {
            ProgressScreen(
                onTab = { openRootTab(it) },
                onOpenTask = { taskId -> nav.navigate(AppRoutes.task(taskId)) },
                onOpenPlan = { openRootTab(MainTab.PLAN) },
                onOpenCatalog = { openRootTab(MainTab.CATALOG) },
            )
        }

        composable(AppRoutes.PROFILE) {
            ProfileScreen(
                onTab = { openRootTab(it) },
                onLoggedOut = { resetTo(AppRoutes.AUTH) },
                onAccountDeleted = { resetTo(AppRoutes.AUTH) },
                onEditGoal = { exam -> nav.navigate(AppRoutes.goalSetup(exam.apiValue, edit = true)) },
                onChangeExam = { resetTo(AppRoutes.EXAM_SELECT) },
                onOpenHistory = { nav.navigate(AppRoutes.HISTORY) },
                onOpenMistakes = { nav.navigate(AppRoutes.MISTAKES) },
                onOpenSupport = { nav.navigate(AppRoutes.SUPPORT) },
                onOpenBilling = { nav.navigate(AppRoutes.BILLING) },
            )
        }

        composable(AppRoutes.HISTORY) {
            HistoryScreen(
                onBack = { nav.popBackStack() },
                onOpenDetail = { type, id -> nav.navigate(AppRoutes.historyDetail(type.apiValue, id)) },
                onOpenBilling = { nav.navigate(AppRoutes.BILLING) },
            )
        }

        composable(
            route = AppRoutes.HISTORY_DETAIL,
            arguments = listOf(
                navArgument("type") { type = NavType.StringType },
                navArgument("id") { type = NavType.StringType },
            ),
        ) {
            HistoryDetailScreen(
                onBack = { nav.popBackStack() },
                onOpenBilling = { nav.navigate(AppRoutes.BILLING) },
            )
        }

        composable(AppRoutes.MISTAKES) {
            MistakesScreen(
                onBack = { nav.popBackStack() },
                onOpenTask = { taskId -> nav.navigate(AppRoutes.task(taskId)) },
            )
        }

        composable(AppRoutes.SUPPORT) {
            SupportScreen(
                onOpenTicket = { ticketId -> nav.navigate(AppRoutes.supportTicket(ticketId)) },
                onNewTicket = { nav.navigate(AppRoutes.supportNew()) },
                onBack = { nav.popBackStack() },
            )
        }

        composable(
            route = AppRoutes.SUPPORT_NEW,
            arguments = listOf(
                navArgument("category") { type = NavType.StringType; defaultValue = "other" },
                navArgument("subject") { type = NavType.StringType; defaultValue = "" },
                navArgument("taskId") { type = NavType.StringType; defaultValue = "" },
                navArgument("sessionId") { type = NavType.StringType; defaultValue = "" },
            ),
        ) {
            NewTicketScreen(
                onBack = { nav.popBackStack() },
                onCreated = { ticketId ->
                    nav.navigate(AppRoutes.supportTicket(ticketId)) {
                        popUpTo(AppRoutes.SUPPORT_NEW) { inclusive = true }
                    }
                },
            )
        }

        composable(
            route = AppRoutes.SUPPORT_TICKET,
            arguments = listOf(navArgument("ticketId") { type = NavType.StringType }),
        ) {
            TicketDetailScreen(onBack = { nav.popBackStack() })
        }

        composable(AppRoutes.BILLING) {
            BillingScreen(onBack = { nav.popBackStack() }, embedded = false)
        }

        // ---- Parent cabinet -----------------------------------------------------------------

        composable(AppRoutes.PARENT_HOME) {
            ParentHomeScreen(
                onTab = { openParentTab(it) },
                onOpenChild = { studentId -> nav.navigate(AppRoutes.parentChild(studentId)) },
            )
        }

        composable(AppRoutes.PARENT_BILLING) {
            ParentScaffold(current = ParentTab.SUBSCRIPTION, onSelect = { openParentTab(it) }) { padding ->
                Box(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
                    BillingScreen(embedded = true)
                }
            }
        }

        composable(AppRoutes.PARENT_SUPPORT) {
            ParentScaffold(current = ParentTab.SUPPORT, onSelect = { openParentTab(it) }) { padding ->
                Box(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
                    SupportScreen(
                        embedded = true,
                        onOpenTicket = { ticketId -> nav.navigate(AppRoutes.supportTicket(ticketId)) },
                        onNewTicket = { nav.navigate(AppRoutes.supportNew()) },
                    )
                }
            }
        }

        composable(AppRoutes.PARENT_PROFILE) {
            ParentProfileScreen(
                onTab = { openParentTab(it) },
                onLoggedOut = { resetTo(AppRoutes.AUTH) },
                onAccountDeleted = { resetTo(AppRoutes.AUTH) },
                onOpenSupport = { openParentTab(ParentTab.SUPPORT) },
            )
        }

        composable(
            route = AppRoutes.PARENT_CHILD,
            arguments = listOf(
                navArgument("studentId") { type = NavType.StringType },
                navArgument("tab") { type = NavType.StringType; defaultValue = "overview" },
            ),
        ) { entry ->
            val studentId = entry.arguments?.getString("studentId").orEmpty()
            ChildDetailScreen(
                onBack = { nav.popBackStack() },
                onOpenHistoryDetail = { type, id ->
                    nav.navigate(AppRoutes.parentHistoryDetail(studentId, type.apiValue, id))
                },
            )
        }

        composable(
            route = AppRoutes.PARENT_HISTORY_DETAIL,
            arguments = listOf(
                navArgument("studentId") { type = NavType.StringType },
                navArgument("type") { type = NavType.StringType },
                navArgument("id") { type = NavType.StringType },
            ),
        ) {
            HistoryDetailScreen(
                onBack = { nav.popBackStack() },
                onOpenBilling = { openParentTab(ParentTab.SUBSCRIPTION) },
                onReportViaSupport = { taskId, sessionId ->
                    nav.navigate(
                        AppRoutes.supportNew(
                            category = "ai_answer",
                            subject = "Ошибка в ответе AI",
                            taskId = taskId.orEmpty(),
                            sessionId = sessionId.orEmpty(),
                        ),
                    )
                },
            )
        }

        composable(
            route = AppRoutes.TASK,
            arguments = listOf(navArgument("taskId") { type = NavType.StringType }),
        ) { entry ->
            val taskId = entry.arguments?.getString("taskId").orEmpty()
            TaskScreen(
                taskId = taskId,
                onBack = { nav.popBackStack() },
                onOpenTutor = { sessionId -> nav.navigate(AppRoutes.tutor(sessionId)) },
                onOpenBilling = { nav.navigate(AppRoutes.BILLING) },
            )
        }

        composable(
            route = AppRoutes.TUTOR,
            arguments = listOf(navArgument("sessionId") { type = NavType.StringType }),
        ) { entry ->
            val sessionId = entry.arguments?.getString("sessionId").orEmpty()
            TutorScreen(
                sessionId = sessionId,
                onBack = { nav.popBackStack() },
                onOpenCatalog = { openRootTab(MainTab.CATALOG) },
                onOpenBilling = { nav.navigate(AppRoutes.BILLING) },
            )
        }
    }
}
