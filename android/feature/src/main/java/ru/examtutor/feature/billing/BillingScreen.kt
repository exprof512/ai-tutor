package ru.examtutor.feature.billing

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import ru.examtutor.core.design.EtDialog
import ru.examtutor.core.design.EtIconButton
import ru.examtutor.core.design.EtLinearProgress
import ru.examtutor.core.design.EtTextButton
import ru.examtutor.core.design.EtTopBar
import ru.examtutor.core.design.ExamCard
import ru.examtutor.core.design.ExamTheme
import ru.examtutor.core.design.FilterPill
import ru.examtutor.core.design.NoticeBanner
import ru.examtutor.core.design.NoticeTone
import ru.examtutor.core.design.PrimaryButton
import ru.examtutor.core.design.SecondaryButton
import ru.examtutor.core.design.SectionTitle
import ru.examtutor.core.design.SkeletonCardList
import ru.examtutor.core.design.Space
import ru.examtutor.domain.model.AppError
import ru.examtutor.domain.model.AppResult
import ru.examtutor.domain.model.BillingPlan
import ru.examtutor.domain.model.BillingText
import ru.examtutor.domain.model.PaymentInfo
import ru.examtutor.domain.model.SubscriptionInfo
import ru.examtutor.domain.model.SubscriptionStatus
import ru.examtutor.domain.model.UsageInfo
import ru.examtutor.domain.repository.BillingRepository
import ru.examtutor.domain.util.DateText
import ru.examtutor.feature.components.AppErrorView
import ru.examtutor.feature.components.AppInlineError
import ru.examtutor.feature.components.ScreenHeader
import ru.examtutor.feature.components.StatusPill
import ru.examtutor.feature.components.StatusTone
import javax.inject.Inject

data class BillingUiState(
    val loading: Boolean = true,
    val error: AppError? = null,
    val plans: List<BillingPlan> = emptyList(),
    val region: String = "RU",
    val subscription: SubscriptionStatus? = null,
    val payments: List<PaymentInfo> = emptyList(),
    val period: String = "monthly",
    val checkingOutPlan: String? = null,
    val action: String? = null,
    val actionError: AppError? = null,
    val actionErrorText: String? = null,
    val successMessage: String? = null,
    val googlePlayNotice: String? = null,
) {
    val busy: Boolean get() = checkingOutPlan != null || action != null
    val ownActive: Boolean
        get() = subscription?.source == "own" && subscription?.subscription?.isActive == true
    val planByCode: Map<String, BillingPlan> get() = plans.associateBy { it.code }
}

@HiltViewModel
class BillingViewModel @Inject constructor(
    private val repository: BillingRepository,
) : ViewModel() {

    private val _state = MutableStateFlow(BillingUiState())
    val state: StateFlow<BillingUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load() {
        _state.update { it.copy(loading = it.plans.isEmpty() && it.subscription == null, error = null) }
        viewModelScope.launch {
            coroutineScope {
                val plansDeferred = async { repository.plans() }
                val subscriptionDeferred = async { repository.subscription() }
                val paymentsDeferred = async { repository.payments() }
                val plans = plansDeferred.await()
                val subscription = subscriptionDeferred.await()
                val payments = paymentsDeferred.await()
                when {
                    plans is AppResult.Failure -> _state.update { it.copy(loading = false, error = plans.error) }
                    subscription is AppResult.Failure -> _state.update { it.copy(loading = false, error = subscription.error) }
                    plans is AppResult.Success && subscription is AppResult.Success -> _state.update {
                        it.copy(
                            loading = false,
                            error = null,
                            plans = plans.data.plans,
                            region = plans.data.region,
                            subscription = subscription.data,
                            payments = (payments as? AppResult.Success)?.data ?: it.payments,
                        )
                    }
                }
            }
        }
    }

    private fun refreshData() {
        viewModelScope.launch {
            coroutineScope {
                val plansDeferred = async { repository.plans() }
                val subscriptionDeferred = async { repository.subscription() }
                val paymentsDeferred = async { repository.payments() }
                val plans = plansDeferred.await()
                val subscription = subscriptionDeferred.await()
                val payments = paymentsDeferred.await()
                _state.update { state ->
                    state.copy(
                        plans = (plans as? AppResult.Success)?.data?.plans ?: state.plans,
                        subscription = (subscription as? AppResult.Success)?.data ?: state.subscription,
                        payments = (payments as? AppResult.Success)?.data ?: state.payments,
                        loading = false,
                        error = null,
                    )
                }
            }
        }
    }

    fun setPeriod(period: String) {
        if (period != "monthly" && period != "yearly") return
        _state.update { it.copy(period = period) }
    }

    fun checkout(plan: BillingPlan) {
        val current = _state.value
        if (current.busy) return
        _state.update {
            it.copy(
                checkingOutPlan = plan.code,
                actionError = null,
                actionErrorText = null,
                successMessage = null,
                googlePlayNotice = null,
            )
        }
        viewModelScope.launch {
            when (val result = repository.checkout(plan.code, current.period, current.region)) {
                is AppResult.Success -> {
                    val data = result.data
                    if (data.provider == "google_play" || data.requiresClientConfirmation) {
                        _state.update {
                            it.copy(
                                checkingOutPlan = null,
                                googlePlayNotice = "Google Play покупки требуют Play Console. В локальной сборке используй mock-оплату — она активирует подписку сразу. Реальная покупка Google Play не проведена.",
                            )
                        }
                    } else {
                        _state.update {
                            it.copy(
                                checkingOutPlan = null,
                                successMessage = data.message.ifBlank {
                                    "Подписка «${plan.name.ifBlank { plan.code }}» активирована (mock-оплата)."
                                },
                            )
                        }
                        refreshData()
                    }
                }
                is AppResult.Failure -> {
                    _state.update { it.copy(checkingOutPlan = null, actionError = result.error) }
                    if ((result.error as? AppError.Api)?.code == "subscription_exists") refreshData()
                }
            }
        }
    }

    fun cancel(subscriptionId: String) {
        if (_state.value.busy) return
        _state.update {
            it.copy(
                action = "cancel:$subscriptionId",
                actionError = null,
                actionErrorText = null,
                successMessage = null,
                googlePlayNotice = null,
            )
        }
        viewModelScope.launch {
            when (val result = repository.cancel(subscriptionId, immediate = false)) {
                is AppResult.Success -> {
                    _state.update {
                        it.copy(
                            action = null,
                            subscription = result.data,
                            successMessage = "Подписка отменена. Доступ сохранится до конца оплаченного периода.",
                        )
                    }
                    refreshData()
                }
                is AppResult.Failure -> _state.update { it.copy(action = null, actionError = result.error) }
            }
        }
    }

    fun resume(subscriptionId: String) {
        if (_state.value.busy) return
        _state.update {
            it.copy(
                action = "resume:$subscriptionId",
                actionError = null,
                actionErrorText = null,
                successMessage = null,
                googlePlayNotice = null,
            )
        }
        viewModelScope.launch {
            when (val result = repository.resume(subscriptionId)) {
                is AppResult.Success -> {
                    _state.update {
                        it.copy(
                            action = null,
                            subscription = result.data,
                            successMessage = "Подписка снова активна и будет продлеваться автоматически.",
                        )
                    }
                    refreshData()
                }
                is AppResult.Failure -> _state.update { it.copy(action = null, actionError = result.error) }
            }
        }
    }

    fun restore() {
        if (_state.value.busy) return
        _state.update {
            it.copy(
                action = "restore",
                actionError = null,
                actionErrorText = null,
                successMessage = null,
                googlePlayNotice = null,
            )
        }
        viewModelScope.launch {
            when (val result = repository.restore()) {
                is AppResult.Success -> {
                    val status = result.data
                    val sub = status.subscription
                    _state.update {
                        it.copy(
                            action = null,
                            subscription = status,
                            successMessage = if (sub != null && sub.isActive) {
                                "Подписка синхронизирована: «${sub.planName.ifBlank { sub.planCode }}»."
                            } else {
                                "Активных подписок не найдено. Действует тариф «${status.effectivePlan.name}»."
                            },
                        )
                    }
                    refreshData()
                }
                is AppResult.Failure -> _state.update { it.copy(action = null, actionError = result.error) }
            }
        }
    }

    fun clearMessages() = _state.update {
        it.copy(actionError = null, actionErrorText = null, successMessage = null, googlePlayNotice = null)
    }
}

@Composable
fun BillingScreen(
    onBack: (() -> Unit)? = null,
    embedded: Boolean = false,
) {
    val vm: BillingViewModel = hiltViewModel()
    val state by vm.state.collectAsStateWithLifecycle()
    val colors = ExamTheme.colors
    var cancelTarget by remember { mutableStateOf<SubscriptionInfo?>(null) }

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        if (embedded || onBack == null) {
            ScreenHeader(
                title = "Подписка и тарифы",
                subtitle = "Текущий план, лимиты и история платежей.",
            )
        } else {
            EtTopBar(
                title = "Подписка и тарифы",
                subtitle = "План, лимиты и оплата",
                onBack = onBack,
                actions = {
                    EtIconButton(
                        icon = Icons.Rounded.Refresh,
                        contentDescription = "Обновить подписку",
                        onClick = vm::load,
                        enabled = !state.loading && !state.busy,
                    )
                },
            )
        }
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = Space.x4, end = Space.x4, top = Space.x2, bottom = Space.x8),
            verticalArrangement = Arrangement.spacedBy(Space.x3),
        ) {
            when {
                state.loading && state.plans.isEmpty() -> item(key = "loading") { SkeletonCardList(count = 4, showHeader = false) }
                state.error != null && state.plans.isEmpty() -> item(key = "error") {
                    AppErrorView(
                        error = state.error!!,
                        onRetry = vm::load,
                        title = "Не удалось загрузить тарифы",
                        modifier = Modifier.fillMaxWidth().heightIn(min = 360.dp),
                    )
                }
                else -> {
                    if (state.successMessage != null) {
                        item(key = "success") {
                            NoticeBanner(
                                text = state.successMessage!!,
                                tone = NoticeTone.SUCCESS,
                                actionLabel = "Скрыть",
                                onAction = vm::clearMessages,
                            )
                        }
                    }
                    if (state.googlePlayNotice != null) {
                        item(key = "gp-notice") {
                            NoticeBanner(
                                text = state.googlePlayNotice!!,
                                tone = NoticeTone.WARNING,
                                actionLabel = "Скрыть",
                                onAction = vm::clearMessages,
                            )
                        }
                    }
                    if (state.actionError != null || state.actionErrorText != null) {
                        item(key = "action-error") {
                            AppInlineError(
                                error = state.actionError ?: AppError.Unexpected(state.actionErrorText),
                                onRetry = vm::clearMessages,
                                retryLabel = "Скрыть",
                            )
                        }
                    }
                    item(key = "current") {
                        CurrentPlanCard(
                            state = state,
                            onCancel = { cancelTarget = it },
                            onResume = { vm.resume(it) },
                        )
                    }
                    item(key = "plans-title") {
                        Column {
                            SectionTitle(title = "Тарифы", overline = "ВЫБЕРИ ПЛАН")
                            Spacer(Modifier.height(4.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(Space.x2)) {
                                FilterPill(
                                    text = "Месяц",
                                    selected = state.period == "monthly",
                                    onClick = { vm.setPeriod("monthly") },
                                    enabled = !state.busy,
                                )
                                FilterPill(
                                    text = "Год",
                                    selected = state.period == "yearly",
                                    onClick = { vm.setPeriod("yearly") },
                                    enabled = !state.busy,
                                )
                            }
                        }
                    }
                    items(state.plans.size, key = { "plan:" + state.plans[it].code }) { index ->
                        val plan = state.plans[index]
                        PlanCard(
                            plan = plan,
                            state = state,
                            onCheckout = { vm.checkout(plan) },
                        )
                    }
                    item(key = "restore") {
                        SecondaryButton(
                            text = "Восстановить покупки",
                            onClick = vm::restore,
                            modifier = Modifier.fillMaxWidth(),
                            loading = state.action == "restore",
                            enabled = !state.busy || state.action == "restore",
                            icon = Icons.Rounded.Refresh,
                        )
                    }
                    item(key = "restore-note") {
                        Text(
                            text = "Проверит активные покупки на сервере и синхронизирует подписку. В локальной сборке работает mock-режим; Google Play покупки требуют Play Console.",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                        )
                    }
                    if (state.subscription?.history?.isNotEmpty() == true) {
                        item(key = "sub-history-title") {
                            SectionTitle(title = "История подписок", overline = "ПОДПИСКИ")
                        }
                        items(state.subscription!!.history.size, key = { "hist:" + state.subscription!!.history[it].id + ":" + it }) { index ->
                            SubscriptionHistoryCard(state.subscription!!.history[index])
                        }
                    }
                    item(key = "payments-title") {
                        SectionTitle(title = "История платежей", overline = "ПЛАТЕЖИ")
                    }
                    if (state.payments.isEmpty()) {
                        item(key = "payments-empty") {
                            Text(
                                text = "Платежей пока нет. После mock-оплаты здесь появится запись о платеже.",
                                style = MaterialTheme.typography.bodyMedium,
                                color = colors.onSurfaceVariant,
                            )
                        }
                    } else {
                        items(state.payments, key = { "pay:" + it.id }) { payment ->
                            PaymentRow(payment)
                        }
                    }
                    item(key = "pricing-note") {
                        Text(
                            text = "Цены, лимиты и состав тарифов задаются на сервере. Если цена не настроена, оплата в локальном режиме проходит как mock без списания денег. Приложение не запрашивает и не хранит данные карт.",
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.muted,
                        )
                    }
                }
            }
        }
    }

    val target = cancelTarget
    if (target != null) {
        val end = DateText.formatDateTime(target.currentPeriodEnd).ifBlank { "окончания оплаченного периода" }
        EtDialog(
            title = "Отменить подписку?",
            message = "Доступ к платным возможностям сохранится до $end. Подписка больше не будет продлеваться. Возобновить её можно до окончания периода.",
            confirmLabel = "Отменить подписку",
            dismissLabel = "Оставить",
            onConfirm = {
                cancelTarget = null
                vm.cancel(target.id)
            },
            onDismiss = { cancelTarget = null },
            destructive = true,
            loading = state.action == "cancel:${target.id}",
            icon = Icons.Rounded.ErrorOutline,
        )
    }
}

@Composable
private fun CurrentPlanCard(
    state: BillingUiState,
    onCancel: (SubscriptionInfo) -> Unit,
    onResume: (String) -> Unit,
) {
    val colors = ExamTheme.colors
    val status = state.subscription ?: return
    ExamCard(modifier = Modifier.fillMaxWidth(), borderColor = colors.primary) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = "ТЕКУЩИЙ ТАРИФ",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
                modifier = Modifier.weight(1f),
            )
            StatusPill(text = status.sourceLabel, tone = if (status.source == "free") StatusTone.NEUTRAL else StatusTone.INFO)
        }
        Spacer(Modifier.height(6.dp))
        Text(
            text = status.effectivePlan.name,
            style = MaterialTheme.typography.headlineSmall,
            color = colors.onSurface,
        )
        val own = status.subscription
        if (own != null && status.source == "own") {
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                StatusPill(
                    text = own.statusLabel,
                    tone = when (own.status) {
                        "active", "trialing" -> StatusTone.SUCCESS
                        "past_due" -> StatusTone.WARNING
                        else -> StatusTone.NEUTRAL
                    },
                )
                StatusPill(text = own.periodLabel)
                StatusPill(text = own.providerLabel)
            }
            Spacer(Modifier.height(8.dp))
            val periodText = buildString {
                own.currentPeriodEnd?.let { DateText.formatDateFromIso(it).takeIf { d -> d.isNotBlank() } }?.let { append("Действует до $it. ") }
                own.actionHint?.let { append(it) }
            }
            if (periodText.isNotBlank()) {
                Text(text = periodText, style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant)
            }
            if (own.status == "active" || own.status == "trialing") {
                Spacer(Modifier.height(10.dp))
                if (own.cancelAtPeriodEnd) {
                    PrimaryButton(
                        text = "Возобновить подписку",
                        onClick = { onResume(own.id) },
                        modifier = Modifier.fillMaxWidth(),
                        loading = state.action == "resume:${own.id}",
                        enabled = !state.busy || state.action == "resume:${own.id}",
                        icon = Icons.Rounded.Refresh,
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = "Подписка возобновится и будет продлеваться автоматически.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                } else {
                    SecondaryButton(
                        text = "Отменить подписку",
                        onClick = { onCancel(own) },
                        modifier = Modifier.fillMaxWidth(),
                        enabled = !state.busy,
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = "Доступ сохранится до конца оплаченного периода. Средства за текущий период не возвращаются автоматически.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.muted,
                    )
                }
            }
        } else if (status.source == "family" && own != null) {
            Spacer(Modifier.height(8.dp))
            NoticeBanner(
                text = "Действует семейная подписка родителя «${own.planName.ifBlank { own.planCode }}». Управлять ей может только родитель.",
                tone = NoticeTone.INFO,
            )
        } else {
            Spacer(Modifier.height(6.dp))
            Text(
                text = "Базовые возможности доступны без подписки. Оформи Pro или Family, чтобы увеличить лимиты тьютора, диагностик и открыть расширенную аналитику.",
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurfaceVariant,
            )
        }
        if (state.subscription.usage.isNotEmpty()) {
            Spacer(Modifier.height(12.dp))
            Text(text = "ИСПОЛЬЗОВАНИЕ ЛИМИТОВ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
            val order = listOf("ai_messages", "diagnostics", "catalog_attempts")
            val entries = order.mapNotNull { key -> state.subscription.usage[key]?.let { key to it } } +
                state.subscription.usage.filterKeys { it !in order }.entries.map { it.key to it.value }
            entries.forEach { (key, usage) ->
                UsageRow(key, usage)
            }
        }
    }
}

@Composable
private fun UsageRow(key: String, usage: UsageInfo) {
    val colors = ExamTheme.colors
    Column(modifier = Modifier.fillMaxWidth().padding(top = 10.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = BillingText.usageMetricLabel(key),
                style = MaterialTheme.typography.bodyMedium,
                color = colors.onSurface,
                modifier = Modifier.weight(1f),
            )
            val limit = usage.limit
            Text(
                text = if (limit == null) "${usage.used} / без лимита" else "${usage.used} / $limit",
                style = MaterialTheme.typography.labelLarge,
                color = if (limit != null && usage.used >= limit) colors.error else colors.onSurface,
            )
        }
        if (usage.limit != null) {
            Spacer(Modifier.height(4.dp))
            EtLinearProgress(
                progress = usage.ratio,
                color = if (usage.used >= (usage.limit ?: 0)) colors.error else colors.secondary,
                contentDescription = "Использовано ${usage.used} из ${usage.limit}",
            )
        }
        val extra = buildList {
            if (usage.period.isNotBlank()) add(BillingText.periodLabel(usage.period))
            usage.resetsAt?.let { DateText.formatDateTime(it).takeIf { t -> t.isNotBlank() } }?.let { add("сброс $it") }
        }.joinToString(" · ")
        if (extra.isNotBlank()) {
            Spacer(Modifier.height(2.dp))
            Text(text = extra, style = MaterialTheme.typography.bodySmall, color = colors.muted)
        }
    }
}

@Composable
private fun PlanCard(
    plan: BillingPlan,
    state: BillingUiState,
    onCheckout: () -> Unit,
) {
    val colors = ExamTheme.colors
    val isYearly = state.period == "yearly"
    val cents = if (isYearly) plan.priceYearlyCents else plan.priceMonthlyCents
    val priceText = when {
        plan.code == "free" -> "Бесплатно"
        cents == null -> "Цена не настроена"
        else -> BillingText.formatPrice(cents, plan.currency, state.period)
    }
    val highlight = plan.isCurrent || plan.isPopular
    ExamCard(
        modifier = Modifier.fillMaxWidth(),
        borderColor = when {
            plan.isCurrent -> colors.primary
            plan.isPopular -> colors.secondary
            else -> colors.outlineVariant
        },
        containerColor = if (plan.isCurrent) colors.primaryContainer.copy(alpha = 0.35f) else null,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = plan.name.ifBlank { plan.code.replaceFirstChar { it.uppercase() } },
                style = MaterialTheme.typography.titleLarge,
                color = colors.onSurface,
                modifier = Modifier.weight(1f),
            )
            if (plan.isCurrent) StatusPill(text = "Текущий", tone = StatusTone.INFO)
            else if (plan.isPopular) StatusPill(text = "Популярный", tone = StatusTone.SUCCESS)
        }
        if (plan.description.isNotBlank()) {
            Spacer(Modifier.height(4.dp))
            Text(text = plan.description, style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
        }
        Spacer(Modifier.height(8.dp))
        Text(
            text = priceText,
            style = MaterialTheme.typography.headlineSmall,
            color = if (cents == null && plan.code != "free") colors.muted else colors.onSurface,
            fontWeight = FontWeight.Bold,
        )
        if (plan.trialDays > 0) {
            Text(
                text = "Пробный период: ${plan.trialDays} ${if (plan.trialDays % 10 == 1 && plan.trialDays % 100 != 11) "день" else "дней"}",
                style = MaterialTheme.typography.bodySmall,
                color = colors.secondary,
            )
        }
        if (plan.code != "free" && (!plan.pricingConfigured || cents == null)) {
            Spacer(Modifier.height(6.dp))
            NoticeBanner(
                text = "Цена не настроена на сервере (placeholder). В локальном режиме тариф можно оформить через mock-оплату без списания денег.",
                tone = NoticeTone.INFO,
            )
        }
        if (plan.features.isNotEmpty()) {
            Spacer(Modifier.height(10.dp))
            Text(text = "ВОЗМОЖНОСТИ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
            val ordered = BillingText.featureOrder().filter { plan.features.containsKey(it) } +
                plan.features.keys.filter { it !in BillingText.featureOrder() }
            ordered.forEach { key ->
                val enabled = plan.features[key] == true
                Row(
                    modifier = Modifier.fillMaxWidth().padding(top = 5.dp),
                    verticalAlignment = Alignment.Top,
                ) {
                    Icon(
                        imageVector = if (enabled) Icons.Rounded.Check else Icons.Rounded.Close,
                        contentDescription = if (enabled) "Включено" else "Недоступно",
                        tint = if (enabled) colors.success else colors.muted,
                        modifier = Modifier.size(16.dp).padding(top = 2.dp),
                    )
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = BillingText.featureLabel(key),
                        style = MaterialTheme.typography.bodyMedium,
                        color = if (enabled) colors.onSurface else colors.muted,
                        modifier = Modifier.weight(1f),
                    )
                    Text(
                        text = if (enabled) "Да" else "Нет",
                        style = MaterialTheme.typography.labelSmall,
                        color = if (enabled) colors.success else colors.muted,
                    )
                }
            }
        }
        if (plan.limits.isNotEmpty()) {
            Spacer(Modifier.height(10.dp))
            Text(text = "ЛИМИТЫ", style = MaterialTheme.typography.labelSmall, color = colors.muted)
            val ordered = BillingText.limitOrder().filter { plan.limits.containsKey(it) } +
                plan.limits.keys.filter { it !in BillingText.limitOrder() }
            ordered.forEach { key ->
                Row(
                    modifier = Modifier.fillMaxWidth().padding(top = 5.dp),
                    verticalAlignment = Alignment.Top,
                ) {
                    Text(
                        text = BillingText.limitLabel(key),
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.onSurfaceVariant,
                        modifier = Modifier.weight(1f),
                    )
                    Spacer(Modifier.width(8.dp))
                    val raw = plan.limits[key].orEmpty()
                    val value = if (key == "ai_cost_per_day_usd") "$raw USD" else raw
                    Text(
                        text = value,
                        style = MaterialTheme.typography.labelLarge,
                        color = colors.onSurface,
                    )
                }
            }
        }
        Spacer(Modifier.height(12.dp))
        if (plan.isCurrent) {
            SecondaryButton(
                text = "Текущий тариф",
                onClick = {},
                modifier = Modifier.fillMaxWidth(),
                enabled = false,
            )
        } else if (plan.code != "free") {
            val blockedByOwn = state.ownActive
            PrimaryButton(
                text = when {
                    state.checkingOutPlan == plan.code -> "Оформляем…"
                    cents != null -> "Оформить за ${BillingText.formatPrice(cents, plan.currency, state.period)}"
                    else -> "Оформить (mock)"
                },
                onClick = onCheckout,
                modifier = Modifier.fillMaxWidth(),
                loading = state.checkingOutPlan == plan.code,
                enabled = !state.busy && !blockedByOwn,
                icon = Icons.Rounded.Check,
            )
            Spacer(Modifier.height(4.dp))
            Text(
                text = when {
                    blockedByOwn -> "У тебя уже есть активная подписка. Сначала отмени текущую — затем можно оформить другой тариф."
                    plan.googlePlayAvailable -> "Доступна оплата через Google Play — она требует Play Console. В локальной сборке используй mock-оплату."
                    else -> "Локальная оплата (mock): подписка активируется сразу, деньги не списываются. Реальная оплата появится после подключения платёжного провайдера."
                },
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        } else {
            Text(
                text = "Базовый тариф доступен сразу после регистрации.",
                style = MaterialTheme.typography.bodySmall,
                color = colors.muted,
            )
        }
    }
}

@Composable
private fun SubscriptionHistoryCard(sub: SubscriptionInfo) {
    val colors = ExamTheme.colors
    ExamCard(modifier = Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = sub.planName.ifBlank { sub.planCode },
                style = MaterialTheme.typography.titleMedium,
                color = colors.onSurface,
                modifier = Modifier.weight(1f),
            )
            StatusPill(
                text = sub.statusLabel,
                tone = when (sub.status) {
                    "active", "trialing" -> StatusTone.SUCCESS
                    "past_due" -> StatusTone.WARNING
                    else -> StatusTone.NEUTRAL
                },
            )
        }
        Spacer(Modifier.height(4.dp))
        Text(
            text = listOfNotNull(
                sub.periodLabel,
                sub.providerLabel,
                sub.currentPeriodEnd?.let { DateText.formatDateFromIso(it).takeIf { d -> d.isNotBlank() } }?.let { "до $it" },
            ).joinToString(" · "),
            style = MaterialTheme.typography.bodySmall,
            color = colors.onSurfaceVariant,
        )
        if (sub.cancelAtPeriodEnd) {
            Spacer(Modifier.height(4.dp))
            StatusPill(text = "Не продлевается", tone = StatusTone.WARNING)
        }
    }
}

@Composable
private fun PaymentRow(payment: PaymentInfo) {
    val colors = ExamTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(16.dp),
        color = colors.surface,
        border = BorderStroke(1.dp, colors.outlineVariant),
    ) {
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = BillingText.formatCents(payment.amountCents, payment.currency),
                    style = MaterialTheme.typography.titleMedium,
                    color = colors.onSurface,
                    modifier = Modifier.weight(1f),
                )
                StatusPill(
                    text = payment.statusLabel,
                    tone = when (payment.status) {
                        "succeeded" -> StatusTone.SUCCESS
                        "failed" -> StatusTone.ERROR
                        "refunded" -> StatusTone.WARNING
                        else -> StatusTone.NEUTRAL
                    },
                )
            }
            Spacer(Modifier.height(4.dp))
            Text(
                text = listOfNotNull(
                    DateText.formatDateTime(payment.createdAt).takeIf { it.isNotBlank() },
                    payment.providerLabel,
                    payment.periodEnd?.let { DateText.formatDateFromIso(it).takeIf { d -> d.isNotBlank() } }?.let { "до $it" },
                    payment.failureReason?.takeIf { it.isNotBlank() },
                ).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall,
                color = colors.onSurfaceVariant,
            )
            Text(
                text = "ID платежа: ${payment.id}",
                style = MaterialTheme.typography.labelSmall,
                color = colors.muted,
            )
        }
    }
}
