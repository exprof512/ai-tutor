package ru.examtutor.core.markdown

/**
 * Small, safe Markdown subset -> HTML converter for tutor messages.
 *
 * Security model:
 *  - every user/model supplied character is HTML-escaped before any markup is added;
 *  - math segments and inline/fenced code are extracted into placeholders before Markdown is
 *    parsed, so `*`, `_` or backticks inside formulas are never treated as formatting;
 *  - links are rendered as plain `.md-link` spans (the WebView never navigates), so
 *    `javascript:`/custom-scheme URLs can't become clickable;
 *  - no raw HTML from the source text ever reaches the DOM.
 *
 * The output is consumed by the offline KaTeX WebView ([ru.examtutor.core.math.MathText]).
 */
object MarkdownLite {
    private const val PH_OPEN = '\uE000'
    private const val PH_CLOSE = '\uE001'

    private val fenceRegex = Regex("```[a-zA-Z0-9_+-]*\\n?([\\s\\S]*?)```")
    private val inlineCodeRegex = Regex("`([^`\\n]+)`")
    private val mathRegex = Regex(
        "\\$\\$[\\s\\S]+?\\$\\$|\\\\\\[[\\s\\S]+?\\\\\\]|(?<!\\\\)\\$(?!\\$)(?:\\\\.|[^$\\n])+?\\$|\\\\\\([\\s\\S]+?\\\\\\)",
    )
    private val linkRegex = Regex("\\[([^\\]\\n]+)]\\(([^)\\s]+)\\)")
    private val boldStarRegex = Regex("\\*\\*(.+?)\\*\\*")
    private val boldUnderscoreRegex = Regex("__(.+?)__")
    private val strikeRegex = Regex("~~(.+?)~~")
    private val italicStarRegex = Regex("(?<!\\*)\\*(?!\\*)(.+?)(?<!\\*)\\*(?!\\*)")
    private val italicUnderscoreRegex = Regex("(?<![\\w_])_(?!_)(.+?)(?<!_)_(?![\\w_])")
    private val headingRegex = Regex("^(#{1,4})\\s+(.*)$")
    private val bulletRegex = Regex("^\\s*[-*•]\\s+(.*)$")
    private val orderedRegex = Regex("^\\s*(\\d+)[.)]\\s+(.*)$")
    private val quoteRegex = Regex("^\\s*>\\s?(.*)$")
    private val hrRegex = Regex("^\\s*(-{3,}|\\*{3,}|_{3,})\\s*$")

    fun containsMath(text: String): Boolean = mathRegex.containsMatchIn(text)

    fun escapeHtml(value: String): String = buildString(value.length + 16) {
        for (ch in value) {
            when (ch) {
                '&' -> append("&amp;")
                '<' -> append("&lt;")
                '>' -> append("&gt;")
                '"' -> append("&quot;")
                else -> append(ch)
            }
        }
    }

    fun toHtml(source: String): String {
        val normalized = source.replace("\r\n", "\n").replace('\r', '\n').trim()
        if (normalized.isEmpty()) return ""
        val placeholders = mutableListOf<String>()
        fun hold(html: String): String {
            placeholders += html
            return "$PH_OPEN${placeholders.size - 1}$PH_CLOSE"
        }

        // 1. Escape everything first (including math; KaTeX reads decoded DOM text).
        var text = escapeHtml(normalized)

        // 2. Fenced code blocks (already escaped).
        text = fenceRegex.replace(text) { m ->
            val code = m.groupValues[1].trimEnd('\n')
            hold("<pre><code>$code</code></pre>")
        }

        // 3. Inline code.
        text = inlineCodeRegex.replace(text) { m -> hold("<code>${m.groupValues[1]}</code>") }

        // 4. Math segments – protected from Markdown.
        text = mathRegex.replace(text) { m -> hold(m.value) }

        // 5. Inline formatting.
        text = linkRegex.replace(text) { m ->
            val label = m.groupValues[1]
            val url = m.groupValues[2]
            val safe = url.startsWith("http://") || url.startsWith("https://")
            if (safe) "<span class=\"md-link\">$label</span>" else label
        }
        text = boldStarRegex.replace(text) { m -> "<strong>${m.groupValues[1]}</strong>" }
        text = boldUnderscoreRegex.replace(text) { m -> "<strong>${m.groupValues[1]}</strong>" }
        text = strikeRegex.replace(text) { m -> "<s>${m.groupValues[1]}</s>" }
        text = italicStarRegex.replace(text) { m -> "<em>${m.groupValues[1]}</em>" }
        text = italicUnderscoreRegex.replace(text) { m -> "<em>${m.groupValues[1]}</em>" }

        // 6. Block structure line by line.
        val out = StringBuilder(text.length + 64)
        var listType: String? = null
        var paragraphOpen = false
        fun closeList() {
            if (listType != null) {
                out.append("</").append(listType).append(">")
                listType = null
            }
        }
        fun closeParagraph() {
            if (paragraphOpen) {
                out.append("</p>")
                paragraphOpen = false
            }
        }
        fun ensureList(type: String) {
            closeParagraph()
            if (listType != type) {
                closeList()
                out.append("<").append(type).append(">")
                listType = type
            }
        }

        for (rawLine in text.split('\n')) {
            val line = rawLine.trimEnd()
            if (line.isBlank()) {
                closeList()
                closeParagraph()
                continue
            }
            val heading = headingRegex.matchEntire(line.trimStart())
            val bullet = bulletRegex.matchEntire(line)
            val ordered = orderedRegex.matchEntire(line)
            val quote = quoteRegex.matchEntire(line)
            when {
                hrRegex.matches(line) -> {
                    closeList()
                    closeParagraph()
                    out.append("<hr/>")
                }
                heading != null -> {
                    closeList()
                    closeParagraph()
                    out.append("<h2>").append(heading.groupValues[2]).append("</h2>")
                }
                bullet != null -> {
                    ensureList("ul")
                    out.append("<li>").append(bullet.groupValues[1]).append("</li>")
                }
                ordered != null -> {
                    ensureList("ol")
                    out.append("<li>").append(ordered.groupValues[2]).append("</li>")
                }
                quote != null -> {
                    closeList()
                    closeParagraph()
                    out.append("<blockquote>").append(quote.groupValues[1]).append("</blockquote>")
                }
                else -> {
                    closeList()
                    if (!paragraphOpen) {
                        out.append("<p>")
                        paragraphOpen = true
                    } else {
                        out.append("<br/>")
                    }
                    out.append(line.trimStart())
                }
            }
        }
        closeList()
        closeParagraph()

        // 7. Restore protected segments. Values are already HTML-safe.
        var html = out.toString()
        for (i in placeholders.indices.reversed()) {
            html = html.replace("$PH_OPEN$i$PH_CLOSE", placeholders[i])
        }
        return html
    }

    /**
     * Plain-text rendering for contexts where formulas are not rendered (catalog previews,
     * accessibility fallbacks, plain messages without math).
     */
    fun toPlain(source: String): String {
        var text = source.replace("\r\n", "\n").trim()
        if (text.isEmpty()) return ""
        text = fenceRegex.replace(text) { m -> m.groupValues[1].trim() }
        text = inlineCodeRegex.replace(text) { m -> m.groupValues[1] }
        text = linkRegex.replace(text) { m -> m.groupValues[1] }
        text = boldStarRegex.replace(text) { m -> m.groupValues[1] }
        text = boldUnderscoreRegex.replace(text) { m -> m.groupValues[1] }
        text = strikeRegex.replace(text) { m -> m.groupValues[1] }
        text = italicStarRegex.replace(text) { m -> m.groupValues[1] }
        text = italicUnderscoreRegex.replace(text) { m -> m.groupValues[1] }
        text = text.replace(Regex("^\\s*#{1,4}\\s+", RegexOption.MULTILINE), "")
        text = text.replace(Regex("^\\s*>\\s?", RegexOption.MULTILINE), "")
        text = text.replace(Regex("^\\s*[-*•]\\s+", RegexOption.MULTILINE), "• ")
        text = text.replace(Regex("^\\s*([-*_]){3,}\\s*$", RegexOption.MULTILINE), "")
        return text.trim()
    }
}
