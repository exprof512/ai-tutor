package ru.examtutor.feature.splash

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import ru.examtutor.core.design.ExamMark
import ru.examtutor.feature.navigation.SplashTarget

private val SplashTop = Color(0xFF0E0A24)
private val SplashMid = Color(0xFF221B78)
private val SplashBottom = Color(0xFF4A42D4)

/**
 * Brand moment. Pure UI: the app-level SplashViewModel resolves the token/onboarding state and
 * passes [target]; once it is non-null the screen navigates away (the graph pops Splash).
 */
@Composable
fun SplashScreen(
    target: SplashTarget?,
    onNavigate: (SplashTarget) -> Unit,
) {
    var visible by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { visible = true }
    val scale by animateFloatAsState(
        targetValue = if (visible) 1f else 0.84f,
        animationSpec = tween(durationMillis = 700, easing = FastOutSlowInEasing),
        label = "splashScale",
    )
    val alpha by animateFloatAsState(
        targetValue = if (visible) 1f else 0f,
        animationSpec = tween(durationMillis = 600),
        label = "splashAlpha",
    )
    val taglineAlpha by animateFloatAsState(
        targetValue = if (visible) 1f else 0f,
        animationSpec = tween(durationMillis = 600, delayMillis = 260),
        label = "splashTagline",
    )
    LaunchedEffect(target) {
        if (target != null) onNavigate(target)
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Brush.verticalGradient(listOf(SplashTop, SplashMid, SplashBottom))),
    ) {
        // Decorative route + sparkles; purely visual.
        Canvas(Modifier.fillMaxSize()) {
            val w = size.width
            val h = size.height
            drawCircle(color = Color.White.copy(alpha = 0.05f), radius = w * 0.55f, center = Offset(w * 0.95f, h * 0.12f))
            drawCircle(color = Color.White.copy(alpha = 0.045f), radius = w * 0.42f, center = Offset(w * 0.05f, h * 0.86f))
            drawCircle(color = Color(0xFFFFE8D6).copy(alpha = 0.07f), radius = w * 0.28f, center = Offset(w * 0.82f, h * 0.78f))
            val p1 = Offset(w * 0.10f, h * 0.78f)
            val p2 = Offset(w * 0.24f, h * 0.70f)
            val p3 = Offset(w * 0.36f, h * 0.76f)
            val p4 = Offset(w * 0.52f, h * 0.64f)
            val route = Path().apply {
                moveTo(p1.x, p1.y)
                lineTo(p2.x, p2.y)
                lineTo(p3.x, p3.y)
                lineTo(p4.x, p4.y)
            }
            drawPath(route, color = Color.White.copy(alpha = 0.18f), style = Stroke(width = 2.5f * density, cap = StrokeCap.Round))
            listOf(p1, p2, p3, p4).forEach { point ->
                drawCircle(color = Color.White.copy(alpha = 0.28f), radius = 5f * density, center = point)
            }
            drawCircle(color = Color(0xFFFFE8D6).copy(alpha = 0.5f), radius = 9f * density, center = Offset(w * 0.86f, h * 0.26f))
            drawCircle(color = Color.White.copy(alpha = 0.32f), radius = 4f * density, center = Offset(w * 0.14f, h * 0.32f))
            drawCircle(color = Color.White.copy(alpha = 0.28f), radius = 3f * density, center = Offset(w * 0.72f, h * 0.42f))
        }

        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .padding(horizontal = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Spacer(Modifier.weight(0.9f))
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                modifier = Modifier.graphicsLayer {
                    scaleX = scale
                    scaleY = scale
                    this.alpha = alpha
                },
            ) {
                ExamMark(
                    size = 96.dp,
                    containerColor = Color(0xFF6C63FF),
                    lineColor = Color.White,
                    sparkColor = Color(0xFFFFE8D6),
                )
                Spacer(Modifier.height(24.dp))
                Text(
                    text = "ExamTutor",
                    color = Color.White,
                    fontSize = 42.sp,
                    lineHeight = 48.sp,
                    fontWeight = FontWeight.Bold,
                    letterSpacing = (-1.2).sp,
                )
                Spacer(Modifier.height(12.dp))
                Text(
                    text = "Не ответ, а умение решать",
                    color = Color(0xFFFFE8D6),
                    style = MaterialTheme.typography.titleMedium,
                    textAlign = TextAlign.Center,
                )
            }
            Spacer(Modifier.height(20.dp))
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                modifier = Modifier.graphicsLayer { this.alpha = taglineAlpha },
            ) {
                Box(
                    Modifier
                        .width(40.dp)
                        .height(3.dp)
                        .background(Color(0xFFFFE8D6).copy(alpha = 0.8f), RoundedCornerShape(999.dp)),
                )
                Spacer(Modifier.height(16.dp))
                Text(
                    text = "AI-репетитор по математике\nдля ОГЭ и ЕГЭ",
                    color = Color(0xFFD9D6FF),
                    style = MaterialTheme.typography.bodyLarge,
                    textAlign = TextAlign.Center,
                )
            }
            Spacer(Modifier.weight(1f))
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Bottom,
                modifier = Modifier.padding(bottom = 20.dp),
            ) {
                Text(
                    text = "ОГЭ и ЕГЭ · Математика · 2027",
                    color = Color.White.copy(alpha = 0.62f),
                    style = MaterialTheme.typography.labelMedium,
                    letterSpacing = 0.6.sp,
                )
            }
        }
    }
}
