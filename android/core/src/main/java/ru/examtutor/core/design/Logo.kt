package ru.examtutor.core.design

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

/**
 * Brand mark "Маршрут" (docs/DESIGN_SYSTEM.md §1.3): a rounded square with an ascending
 * three-segment route, nodes and a four-point spark at the final node.
 * Drawn in Compose Canvas so it stays crisp at any size and follows the theme.
 */
@Composable
fun ExamMark(
    modifier: Modifier = Modifier,
    size: Dp = 40.dp,
    containerColor: Color? = null,
    lineColor: Color? = null,
    sparkColor: Color? = null,
) {
    val colors = ExamTheme.colors
    val bg = containerColor ?: if (colors.isDark) colors.primaryContainer else colors.primary
    val line = lineColor ?: if (colors.isDark) colors.onPrimaryContainer else colors.onPrimary
    val spark = sparkColor ?: if (colors.isDark) colors.accent else colors.accentContainer
    val shape = RoundedCornerShape(size * 0.22f)
    Box(
        modifier = modifier
            .size(size)
            .clip(shape)
            .background(bg, shape),
        contentAlignment = Alignment.Center,
    ) {
        Canvas(Modifier.fillMaxSize()) {
            val s = this.size.minDimension
            val p1 = Offset(0.22f * s, 0.71f * s)
            val p2 = Offset(0.40f * s, 0.53f * s)
            val p3 = Offset(0.56f * s, 0.63f * s)
            val p4 = Offset(0.76f * s, 0.34f * s)
            val route = Path().apply {
                moveTo(p1.x, p1.y)
                lineTo(p2.x, p2.y)
                lineTo(p3.x, p3.y)
                lineTo(p4.x, p4.y)
            }
            drawPath(
                path = route,
                color = line,
                style = Stroke(width = 0.075f * s, cap = StrokeCap.Round, join = StrokeJoin.Round),
            )
            listOf(p1, p2, p3).forEach { point ->
                drawCircle(color = bg, radius = 0.058f * s, center = point)
                drawCircle(color = line, radius = 0.045f * s, center = point)
            }
            // Four-point spark at the end of the route.
            val outer = 0.13f * s
            val inner = 0.045f * s
            val star = Path()
            for (i in 0 until 8) {
                val angle = (-90.0 + i * 45.0) * PI / 180.0
                val r = if (i % 2 == 0) outer else inner
                val x = p4.x + (r * cos(angle)).toFloat()
                val y = p4.y + (r * sin(angle)).toFloat()
                if (i == 0) star.moveTo(x, y) else star.lineTo(x, y)
            }
            star.close()
            drawPath(path = star, color = spark)
        }
    }
}

/** Mark + «ЭкзамТьютор» wordmark. */
@Composable
fun ExamBrandRow(
    modifier: Modifier = Modifier,
    markSize: Dp = 36.dp,
    textColor: Color = ExamTheme.colors.onSurface,
    showTagline: Boolean = false,
) {
    Row(modifier = modifier, verticalAlignment = Alignment.CenterVertically) {
        ExamMark(size = markSize)
        Spacer(Modifier.width(10.dp))
        Text(
            text = "ЭкзамТьютор",
            style = MaterialTheme.typography.titleLarge.copy(
                fontWeight = FontWeight.Bold,
                letterSpacing = (-0.5).sp,
            ),
            color = textColor,
        )
    }
}
