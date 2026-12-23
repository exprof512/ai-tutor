package ru.examtutor.core.math

import android.annotation.SuppressLint
import android.graphics.Color as AndroidColor
import android.os.Handler
import android.os.Looper
import android.view.MotionEvent
import android.view.View
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.coroutines.delay
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.SkeletonBlock
import ru.examtutor.core.markdown.LatexPlain
import ru.examtutor.core.markdown.MarkdownLite
import java.io.ByteArrayInputStream

/**
 * Renders Markdown + LaTeX (`$...$`, `$$...$$`, `\(...\)`, `\[...\]`) fully offline.
 *
 * Choice (see docs/ANDROID.md): KaTeX 0.16.11 bundled in `core/src/main/assets/katex/` and
 * rendered in a locked-down WebView. Text without math never creates a WebView — it is drawn as
 * a regular Compose [Text]. If the WebView fails or doesn't report a height within 3 seconds,
 * the composable degrades to a readable Unicode fallback ([LatexPlain.toPlain]).
 *
 * Security: all source text is HTML-escaped by [MarkdownLite]; math is protected from Markdown;
 * JS is local only; external requests are blocked in `shouldInterceptRequest`; links are never
 * clickable inside the WebView; the only JS bridge surface is height/error reporting.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun MathText(
    text: String,
    modifier: Modifier = Modifier,
    style: TextStyle = MaterialTheme.typography.bodyLarge,
    color: Color = MaterialTheme.colorScheme.onSurface,
    codeBackground: Color? = null,
    fallbackText: String? = null,
) {
    val colors = ExamTheme.colors
    val hasMath = remember(text) { MarkdownLite.containsMath(text) }
    if (!hasMath) {
        val plain = remember(text) { MarkdownLite.toPlain(text) }
        Text(
            text = plain,
            modifier = modifier,
            style = style,
            color = color,
        )
        return
    }

    val density = LocalDensity.current
    val fontSizePx = with(density) { style.fontSize.value * fontScale }.coerceAtLeast(12f)
    val lineHeightPx = with(density) {
        (if (style.lineHeight.isSp) style.lineHeight.value else style.fontSize.value * 1.4f) * fontScale
    }.coerceAtLeast(fontSizePx * 1.25f)
    val textCss = color.toCss()
    val mutedCss = colors.muted.toCss()
    val primaryCss = colors.primary.toCss()
    val borderCss = colors.outlineVariant.toCss()
    val codeBgCss = (codeBackground ?: colors.surfaceHigh).toCss()
    val errorCss = colors.error.toCss()

    val html = remember(text, textCss, codeBgCss, primaryCss, fontSizePx, lineHeightPx) {
        buildMathHtml(
            bodyHtml = MarkdownLite.toHtml(text),
            textCss = textCss,
            mutedCss = mutedCss,
            primaryCss = primaryCss,
            borderCss = borderCss,
            codeBgCss = codeBgCss,
            errorCss = errorCss,
            fontSizePx = fontSizePx,
            lineHeightPx = lineHeightPx,
        )
    }

    val heightState = remember { mutableStateOf(0) }
    val failedState = remember { mutableStateOf(false) }
    val mainHandler = remember { Handler(Looper.getMainLooper()) }
    val bridge = remember {
        MathBridge().apply {
            onHeight = { h ->
                mainHandler.post {
                    if (h > 0) heightState.value = h.coerceIn(1, 8000)
                }
            }
            onError = { mainHandler.post { failedState.value = true } }
        }
    }
    val failed = failedState.value
    val heightDp = heightState.value

    // Reset per content; if the page never reports a height, fall back to plain text.
    LaunchedEffect(html) {
        heightState.value = 0
        failedState.value = false
        delay(3000)
        if (heightState.value == 0 && !failedState.value) failedState.value = true
    }

    val accessible = remember(text) { LatexPlain.toAccessible(MarkdownLite.toPlain(text)) }
    if (failed) {
        val plain = remember(fallbackText, text) { fallbackText ?: LatexPlain.toPlain(MarkdownLite.toPlain(text)) }
        Text(
            text = plain,
            modifier = modifier.semantics { contentDescription = accessible },
            style = style,
            color = color,
        )
        return
    }

    Box(
        modifier = modifier
            .fillMaxWidth()
            .animateContentSize()
            .semantics(mergeDescendants = true) { contentDescription = accessible },
    ) {
        if (heightDp == 0) {
            // Height placeholder while KaTeX loads — keeps the list from jumping too much.
            SkeletonBlock(
                modifier = Modifier.fillMaxWidth().height(28.dp),
                shape = androidx.compose.foundation.shape.RoundedCornerShape(8.dp),
            )
        }
        AndroidView(
            factory = { context ->
                object : WebView(context) {
                    // The formula view is display-only. Letting the parent LazyColumn handle
                    // touch is essential so the chat remains scrollable over bubbles.
                    override fun onTouchEvent(event: MotionEvent?): Boolean = false
                    override fun dispatchTouchEvent(event: MotionEvent?): Boolean = false
                }.apply {
                    tag = null
                    setBackgroundColor(AndroidColor.TRANSPARENT)
                    isVerticalScrollBarEnabled = false
                    isHorizontalScrollBarEnabled = false
                    overScrollMode = View.OVER_SCROLL_NEVER
                    isFocusable = false
                    isFocusableInTouchMode = false
                    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
                    settings.apply {
                        javaScriptEnabled = true
                        domStorageEnabled = false
                        allowFileAccess = false
                        allowContentAccess = false
                        allowFileAccessFromFileURLs = false
                        allowUniversalAccessFromFileURLs = false
                        javaScriptCanOpenWindowsAutomatically = false
                        builtInZoomControls = false
                        displayZoomControls = false
                        setSupportZoom(false)
                        mediaPlaybackRequiresUserGesture = true
                        cacheMode = WebSettings.LOAD_NO_CACHE
                        textZoom = 100
                    }
                    addJavascriptInterface(bridge, "ExamMath")
                    webViewClient = object : WebViewClient() {
                        override fun shouldInterceptRequest(
                            view: WebView?,
                            request: WebResourceRequest?,
                        ): WebResourceResponse? {
                            val url = request?.url?.toString().orEmpty()
                            val allowed = url.startsWith("file:///android_asset/katex/") ||
                                url.startsWith("about:blank") || url.startsWith("data:")
                            if (allowed) return super.shouldInterceptRequest(view, request)
                            return WebResourceResponse(
                                "text/plain",
                                "utf-8",
                                403,
                                "Blocked",
                                emptyMap(),
                                ByteArrayInputStream(ByteArray(0)),
                            )
                        }

                        override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean = true

                        override fun onReceivedError(
                            view: WebView?,
                            request: WebResourceRequest?,
                            error: WebResourceError?,
                        ) {
                            if (request?.isForMainFrame == true) failedState.value = true
                        }

                        override fun onPageFinished(view: WebView?, url: String?) {
                            view?.evaluateJavascript(
                                "try { if (window.__render) window.__render(); if (window.__reportHeight) window.__reportHeight(); } catch (e) { if (window.ExamMath) window.ExamMath.postError(String(e)); }",
                                null,
                            )
                        }
                    }
                }
            },
            modifier = Modifier
                .fillMaxWidth()
                .height(if (heightDp > 0) (heightDp + 2).dp else 28.dp),
            update = { web ->
                if (web.tag != html) {
                    web.tag = html
                    web.loadDataWithBaseURL("file:///android_asset/", html, "text/html", "utf-8", null)
                }
            },
            onRelease = { web ->
                runCatching {
                    web.stopLoading()
                    web.removeJavascriptInterface("ExamMath")
                    web.loadUrl("about:blank")
                    web.destroy()
                }
            },
        )
    }
}

private fun Color.toCss(): String = String.format("#%06X", 0xFFFFFF and toArgb())

private class MathBridge {
    var onHeight: ((Int) -> Unit)? = null
    var onError: ((String) -> Unit)? = null

    @JavascriptInterface
    fun postHeight(height: Int) {
        onHeight?.invoke(height)
    }

    @JavascriptInterface
    fun postError(message: String) {
        onError?.invoke(message)
    }
}

private fun buildMathHtml(
    bodyHtml: String,
    textCss: String,
    mutedCss: String,
    primaryCss: String,
    borderCss: String,
    codeBgCss: String,
    errorCss: String,
    fontSizePx: Float,
    lineHeightPx: Float,
): String {
    val css = """
        html, body {
          margin: 0;
          padding: 0;
          background: transparent;
          color: $textCss;
          font-family: -apple-system, Roboto, "Noto Sans", "Droid Sans", sans-serif;
          font-size: ${fontSizePx}px;
          line-height: ${lineHeightPx}px;
          -webkit-text-size-adjust: 100%;
          word-wrap: break-word;
          overflow-wrap: anywhere;
        }
        #content { padding: 0; }
        p { margin: 0 0 0.55em 0; }
        p:last-child { margin-bottom: 0; }
        h2 { font-size: 1.08em; line-height: 1.35; margin: 0.35em 0; font-weight: 700; color: $textCss; }
        ul, ol { margin: 0.15em 0 0.5em; padding-left: 1.25em; }
        li { margin: 0.15em 0; }
        blockquote { margin: 0.4em 0; padding: 0.25em 0.7em; border-left: 3px solid $borderCss; color: $mutedCss; }
        strong { font-weight: 700; }
        em { font-style: italic; }
        code { font-family: "Roboto Mono", monospace; font-size: 0.92em; background: $codeBgCss; padding: 1px 4px; border-radius: 5px; }
        pre { background: $codeBgCss; padding: 8px 10px; border-radius: 8px; overflow-x: auto; margin: 0.4em 0; white-space: pre-wrap; }
        pre code { background: transparent; padding: 0; }
        a, .md-link { color: $primaryCss; text-decoration: underline; }
        hr { border: none; border-top: 1px solid $borderCss; margin: 0.6em 0; }
        .katex { font-size: 1.06em; color: $textCss; }
        .katex-display { margin: 0.45em 0; padding: 2px 0; overflow-x: auto; overflow-y: hidden; }
        .katex-display > .katex { white-space: nowrap; }
        .katex-error { color: $errorCss !important; }
    """.trimIndent()

    val script = """
        (function () {
          var D = String.fromCharCode(36);
          window.__reportHeight = function () {
            try {
              var h = Math.ceil(document.documentElement.getBoundingClientRect().height);
              if (document.body) {
                h = Math.max(h, Math.ceil(document.body.scrollHeight), Math.ceil(document.body.getBoundingClientRect().height));
              }
              if (window.ExamMath && window.ExamMath.postHeight) { window.ExamMath.postHeight(h); }
            } catch (e) {
              if (window.ExamMath && window.ExamMath.postError) { window.ExamMath.postError(String(e)); }
            }
          };
          window.__render = function () {
            try {
              if (window.renderMathInElement) {
                renderMathInElement(document.getElementById('content'), {
                  delimiters: [
                    { left: D + D, right: D + D, display: true },
                    { left: '\\[', right: '\\]', display: true },
                    { left: D, right: D, display: false },
                    { left: '\\(', right: '\\)', display: false }
                  ],
                  throwOnError: false,
                  strict: 'ignore',
                  trust: false,
                  errorColor: '$errorCss'
                });
              }
              window.__reportHeight();
              if (document.fonts && document.fonts.ready) { document.fonts.ready.then(window.__reportHeight); }
              setTimeout(window.__reportHeight, 50);
              setTimeout(window.__reportHeight, 250);
              setTimeout(window.__reportHeight, 700);
              if (window.ResizeObserver) { new ResizeObserver(function () { window.__reportHeight(); }).observe(document.body); }
              window.addEventListener('resize', window.__reportHeight);
            } catch (e) {
              if (window.ExamMath && window.ExamMath.postError) { window.ExamMath.postError(String(e)); }
            }
          };
          if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', window.__render);
          } else {
            window.__render();
          }
        })();
    """.trimIndent()

    return "<!DOCTYPE html><html lang=\"ru\"><head><meta charset=\"utf-8\">" +
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no\">" +
        "<link rel=\"stylesheet\" href=\"katex/katex.min.css\">" +
        "<style>$css</style></head><body><div id=\"content\">$bodyHtml</div>" +
        "<script src=\"katex/katex.min.js\"></script>" +
        "<script src=\"katex/auto-render.min.js\"></script>" +
        "<script>$script</script></body></html>"
}
