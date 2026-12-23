package ru.examtutor.core.markdown

/**
 * Unicode / speech fallbacks for LaTeX. Used for catalog previews, accessibility labels and
 * when the KaTeX WebView is unavailable, so formulas never become empty placeholders.
 */
object LatexPlain {

    private val fracRegex = Regex("\\\\d?frac\\s*\\{([^{}]*)\\}\\s*\\{([^{}]*)\\}")
    private val sqrtRegex = Regex("\\\\sqrt\\s*(?:\\[([^\\]]*)\\])?\\s*\\{([^{}]*)\\}")
    private val textRegex = Regex("\\\\(?:text|mathrm|mathbf|mathit|textbf|operatorname)\\s*\\{([^{}]*)\\}")
    private val superscriptBraceRegex = Regex("\\^\\s*\\{([^{}]*)\\}")
    private val subscriptBraceRegex = Regex("_\\s*\\{([^{}]*)\\}")
    private val commandRegex = Regex("\\\\[a-zA-Z]+")
    private val spacingRegex = Regex("\\\\[,;:! ]|\\\\quad|\\\\qquad")
    private val delimRegex = Regex("\\$\\$|\\$|\\\\\\(|\\\\\\)|\\\\\\[|\\\\\\]")

    private val symbolCommands = mapOf(
        "cdot" to "·", "times" to "×", "div" to ":", "pm" to "±", "mp" to "∓",
        "le" to "≤", "leq" to "≤", "ge" to "≥", "geq" to "≥", "ne" to "≠", "neq" to "≠",
        "approx" to "≈", "equiv" to "≡", "sim" to "∼", "infty" to "∞",
        "angle" to "∠", "triangle" to "△", "pi" to "π", "alpha" to "α", "beta" to "β",
        "gamma" to "γ", "delta" to "δ", "Delta" to "Δ", "theta" to "θ", "lambda" to "λ",
        "mu" to "μ", "sigma" to "σ", "omega" to "ω", "phi" to "φ", "rho" to "ρ",
        "in" to "∈", "notin" to "∉", "cup" to "∪", "cap" to "∩", "subset" to "⊂",
        "Rightarrow" to "⇒", "Leftarrow" to "⇐", "Leftrightarrow" to "⇔",
        "rightarrow" to "→", "to" to "→", "leftarrow" to "←", "left" to "", "right" to "",
        "sin" to "sin", "cos" to "cos", "tan" to "tan", "log" to "log", "ln" to "ln",
        "lg" to "lg", "lim" to "lim", "sum" to "∑", "prod" to "∏", "int" to "∫",
        "overline" to "", "vec" to "", "displaystyle" to "", "quad" to " ", "qquad" to "  ",
        "lbrace" to "{", "rbrace" to "}", "langle" to "⟨", "rangle" to "⟩",
        "circ" to "°", "degree" to "°", "ldots" to "…", "dots" to "…", "cdots" to "⋯",
        "begin" to "", "end" to "", "text" to "", "mathrm" to "", "mathbf" to "",
    )

    private val wordCommands = mapOf(
        "cdot" to " умножить на ", "times" to " умножить на ", "div" to " разделить на ",
        "le" to " меньше или равно ", "leq" to " меньше или равно ",
        "ge" to " больше или равно ", "geq" to " больше или равно ",
        "ne" to " не равно ", "neq" to " не равно ", "approx" to " примерно равно ",
        "pm" to " плюс-минус ", "infty" to " бесконечность ", "angle" to " угол ",
        "triangle" to " треугольник ", "pi" to " пи ", "alpha" to " альфа ",
        "beta" to " бета ", "Delta" to " дельта ", "theta" to " тета ", "lambda" to " лямбда ",
        "Rightarrow" to " следует ", "rightarrow" to " стремится к ", "to" to " стремится к ",
        "in" to " принадлежит ", "cup" to " объединение ", "cap" to " пересечение ",
        "sin" to " синус ", "cos" to " косинус ", "tan" to " тангенс ",
        "log" to " логарифм ", "ln" to " натуральный логарифм ", "lim" to " предел ",
        "sum" to " сумма ", "int" to " интеграл ", "circ" to " градусов ",
    )

    private fun replaceFractions(text: String): String {
        var current = text
        repeat(6) {
            val next = fracRegex.replace(current) { m -> "(${m.groupValues[1]})/(${m.groupValues[2]})" }
            if (next == current) return current
            current = next
        }
        return current
    }

    private fun replaceSqrt(text: String): String {
        var current = text
        repeat(4) {
            val next = sqrtRegex.replace(current) { m ->
                val index = m.groupValues[1]
                val body = m.groupValues[2]
                if (index.isBlank()) "√($body)" else "$index√($body)"
            }
            if (next == current) return current
            current = next
        }
        return current
    }

    /** Human-readable Unicode approximation (catalog card previews, fallback text). */
    fun toPlain(source: String): String {
        var text = source
        text = textRegex.replace(text) { it.groupValues[1] }
        text = replaceFractions(text)
        text = replaceSqrt(text)
        text = text.replace("^{\\circ}", "°").replace("^\\circ", "°")
        text = superscriptBraceRegex.replace(text) { m ->
            when (m.groupValues[1]) {
                "2" -> "²"
                "3" -> "³"
                "n" -> "ⁿ"
                else -> " в степени ${m.groupValues[1]}"
            }
        }
        text = subscriptBraceRegex.replace(text) { m -> "_${m.groupValues[1]}" }
        text = Regex("\\^([0-9n])").replace(text) { m ->
            when (m.groupValues[1]) {
                "2" -> "²"
                "3" -> "³"
                "n" -> "ⁿ"
                else -> "^${m.groupValues[1]}"
            }
        }
        text = text.replace("{,}", ",")
        text = text.replace("\\\\", "; ")
        text = spacingRegex.replace(text, " ")
        text = text.replace("~", " ")
        text = commandRegex.replace(text) { m ->
            val name = m.value.removePrefix("\\")
            symbolCommands[name] ?: ""
        }
        text = text.replace("{", "").replace("}", "")
        text = delimRegex.replace(text, "")
        return text.replace(Regex("[ \\t]+"), " ").replace(Regex(" *\\n *"), "\n").trim()
    }

    /**
     * Speech-friendly version for TalkBack: commands become Russian words where possible.
     * Stays readable for the rest (keeps numbers and unknown commands' names).
     */
    fun toAccessible(source: String): String {
        var text = source
        text = textRegex.replace(text) { it.groupValues[1] }
        text = replaceFractions(text).let { t ->
            Regex("\\(([^()]*)\\)/\\(([^()]*)\\)").replace(t) { m ->
                "${m.groupValues[1]} делить на ${m.groupValues[2]}"
            }
        }
        text = replaceSqrt(text).let { t ->
            Regex("√\\(([^()]*)\\)").replace(t) { m -> " корень из ${m.groupValues[1]} " }
        }
        text = text.replace("^{\\circ}", " градусов ").replace("^\\circ", " градусов ")
        text = superscriptBraceRegex.replace(text) { m ->
            when (m.groupValues[1]) {
                "2" -> " в квадрате "
                "3" -> " в кубе "
                "n" -> " в степени n "
                else -> " в степени ${m.groupValues[1]} "
            }
        }
        text = Regex("\\^([0-9n])").replace(text) { m ->
            when (m.groupValues[1]) {
                "2" -> " в квадрате "
                "3" -> " в кубе "
                "n" -> " в степени n "
                else -> " в степени ${m.groupValues[1]} "
            }
        }
        text = subscriptBraceRegex.replace(text) { m -> " ${m.groupValues[1]} " }
        text = text.replace("\\\\", ". ")
        text = spacingRegex.replace(text, " ")
        text = commandRegex.replace(text) { m ->
            val name = m.value.removePrefix("\\")
            wordCommands[name] ?: symbolCommands[name] ?: " "
        }
        text = text.replace("{,}", ",").replace("~", " ").replace("{", "").replace("}", "")
        text = delimRegex.replace(text, "")
        return text.replace(Regex("[ \\t]+"), " ").replace(Regex(" *\\n *"), ". ").trim()
    }
}
