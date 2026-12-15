import SwiftUI

// Карточки терминала: баланс счёта, позиция, ордер.

/// Шапка: счёт, капитал, свободно, маржа, PnL. Testnet — крупная пометка, чтобы не спутать с боевым.
struct BalanceHeader: View {
    let account: TradingAccount
    let state: TerminalState?
    let error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                ExchangeBadge(exchange: account.exchange)
                Text(account.name)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(1)
                if account.testnet {
                    Text("TESTNET")
                        .font(.caption.weight(.heavy))
                        .foregroundStyle(.warning)
                }
                Spacer()
            }

            if let balance = state?.balance {
                HeroNumber(text: (balance.equity ?? 0).usdt)
                MetricsGrid {
                    Metric(title: "Доступно", value: balance.available?.usdt ?? "—")
                    Metric(title: "Маржа", value: balance.margin?.usdt ?? "—")
                    Metric(title: "PnL", value: balance.unrealized_pnl?.signedUsdt ?? "—",
                           color: (balance.unrealized_pnl ?? 0).pnlColor)
                }
            } else if let balanceError = state?.balance_error {
                warning("Баланс: \(balanceError)")
            }
            if let warning = account.warning { self.warning(warning) }
            if let error {
                // данные на экране — последние полученные; новые не пришли
                self.warning(state == nil ? error : "Не обновилось: \(error)")
            }
        }
        .card()
    }

    private func warning(_ text: String) -> some View {
        Label(text, systemImage: "exclamationmark.triangle")
            .font(.footnote)
            .foregroundStyle(.warning)
    }
}

// MARK: - Позиция

struct TerminalPositionCard: View {
    let position: TerminalPosition
    let caps: TerminalCaps
    /// Бот из общего списка, если позицию ведёт бот.
    let bot: Bot?
    let onError: (String) -> Void

    @Environment(TerminalStore.self) private var terminal
    @State private var askClose = false
    @State private var askBotClose = false
    @State private var askLimit = false
    @State private var limitText = ""
    @State private var showStops = false
    @State private var done = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            MetricsGrid {
                Metric(title: "Объём", value: position.value_usdt.usdt)
                Metric(title: "Вход", value: position.avg_price.price)
                Metric(title: "Цена", value: position.mark_price.price)
                Metric(title: "Стоп", value: position.stop_loss?.price ?? "—",
                       color: position.stop_loss == nil ? .secondary : .loss)
                Metric(title: "Тейк", value: position.take_profit?.price ?? "—",
                       color: position.take_profit == nil ? .secondary : .profit)
                Metric(title: "Открыта", value: position.openedAt?.formatted(.relative(presentation: .named)) ?? "—")
            }
            if let ref = position.bot {
                botActions(ref)
            } else {
                manualActions
            }
        }
        .card()
        .sensoryFeedback(.success, trigger: done)
        .sheet(isPresented: $showStops) {
            StopsSheet(position: position)
        }
        .confirmationDialog("Закрыть \(position.symbol) \(position.side)", isPresented: $askClose,
                            titleVisibility: .visible) {
            Button("Всё по рынку", role: .destructive) { close(fraction: 1) }
            if caps.partial_close {
                Button("Половину по рынку") { close(fraction: 0.5) }
                Button("Четверть по рынку") { close(fraction: 0.25) }
            }
            if caps.limit {
                Button("Лимитом по цене…") {
                    limitText = position.mark_price.plain
                    askLimit = true
                }
            }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text("Сейчас PnL \(position.unrealized_pnl.signedUsdt) · объём \(position.value_usdt.usdt)")
        }
        .alert("Закрыть лимитом", isPresented: $askLimit) {
            TextField("Цена", text: $limitText)
                .keyboardType(.decimalPad)
            Button("Поставить") {
                guard let price = Double(limitText.replacingOccurrences(of: ",", with: ".")
                                            .filter { !$0.isWhitespace }), price > 0 else {
                    onError("Цена должна быть числом больше нуля")
                    return
                }
                close(fraction: 1, price: price)
            }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text("Вся позиция \(position.symbol) \(position.side) закроется, когда цена дойдёт до указанной (reduce-only).")
        }
        .confirmationDialog("Закрыть через бота", isPresented: $askBotClose, titleVisibility: .visible) {
            Button("Закрыть по рынку", role: .destructive) {
                guard let id = position.bot?.bot_id else { return }
                run { await terminal.closeViaBot(id) }
            }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text("Бот «\(position.bot?.name ?? "")» закроет всю позицию \(position.symbol) \(position.side) по рынку. "
                 + "Сейчас PnL \(position.unrealized_pnl.signedUsdt). Сделка попадёт в историю бота.")
        }
    }

    private var header: some View {
        HStack(spacing: 6) {
            Text(position.symbol).font(.headline)
            SideBadge(side: position.side)
            if let leverage = position.leverage {
                Text("×\(leverage)").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 0) {
                Text(position.unrealized_pnl.signedUsdt)
                    .font(.headline)
                    .monospacedDigit()
                    .foregroundStyle(position.unrealized_pnl.pnlColor)
                    .contentTransition(.numericText())
                Text(position.movePercent.formatted(.number.precision(.fractionLength(2)).sign(strategy: .always())) + " %")
                    .font(.caption)
                    .monospacedDigit()
                    .foregroundStyle(position.movePercent.pnlColor)
            }
        }
    }

    private var manualActions: some View {
        HStack(spacing: 10) {
            Button { showStops = true } label: {
                Label("TP / SL", systemImage: "slider.horizontal.3").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            Button(role: .destructive) { askClose = true } label: {
                Label("Закрыть", systemImage: "xmark").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .tint(.loss)
        }
        .disabled(terminal.isWorking)
    }

    @ViewBuilder
    private func botActions(_ ref: TerminalPosition.BotRef) -> some View {
        Label("Ведёт бот «\(ref.name)» — вручную не трогаем", systemImage: "cpu")
            .font(.footnote)
            .foregroundStyle(.secondary)
        // бумажных ботов форвард-теста на бирже нет, но на всякий случай — только просмотр
        if !(bot?.isPaper ?? false) && bot?.forward_test == nil {
            Button(role: .destructive) { askBotClose = true } label: {
                Label("Закрыть через бота", systemImage: "stop.fill").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .tint(.loss)
            .disabled(terminal.isWorking)
        }
    }

    private func close(fraction: Double, price: Double? = nil) {
        run { await terminal.close(position, fraction: fraction, price: price) }
    }

    private func run(_ action: @escaping () async -> String?) {
        Task {
            if let error = await action() { onError(error) } else { done += 1 }
        }
    }
}

// MARK: - Ордер

struct TerminalOrderCard: View {
    let order: TerminalOrder
    let canCancel: Bool
    let canAmend: Bool
    let onError: (String) -> Void

    @Environment(TerminalStore.self) private var terminal
    @State private var askCancel = false
    @State private var askAmend = false
    @State private var amendText = ""
    @State private var done = 0

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Text(order.symbol).font(.headline)
                    SideBadge(side: order.position_side ?? order.side)
                    Text(order.title).font(.caption).foregroundStyle(.secondary)
                }
                HStack(spacing: 16) {
                    if let price = order.price, price > 0 {
                        Metric(title: "Цена", value: price.price)
                    }
                    if let trigger = order.trigger_price, trigger > 0 {
                        Metric(title: "Триггер", value: trigger.price)
                    }
                    if let qty = order.qty {
                        Metric(title: "Исполнено", value: "\((order.filled_qty ?? 0).formatted()) / \(qty.formatted())")
                    }
                }
            }
            // перенести можно обычную лимитку; стоп и тейк позиции правятся через «TP / SL»
            if canAmend && order.type == "limit" && order.kind == nil {
                Button {
                    amendText = order.price?.plain ?? ""
                    askAmend = true
                } label: {
                    Image(systemName: "pencil")
                }
                .buttonStyle(.glass)
                .disabled(terminal.isWorking)
            }
            if canCancel {
                Button(role: .destructive) { askCancel = true } label: {
                    Image(systemName: "xmark")
                }
                .buttonStyle(.glass)
                .tint(.loss)
                .disabled(terminal.isWorking)
            }
        }
        .card()
        .sensoryFeedback(.success, trigger: done)
        .confirmationDialog("Отменить ордер", isPresented: $askCancel, titleVisibility: .visible) {
            Button("Отменить ордер", role: .destructive) {
                Task {
                    if let error = await terminal.cancel(order) { onError(error) } else { done += 1 }
                }
            }
            Button("Не отменять", role: .cancel) {}
        } message: {
            Text("\(order.symbol) · \(order.title)\(order.price.map { " по \($0.price)" } ?? "")")
        }
        .alert("Перенести ордер", isPresented: $askAmend) {
            TextField("Цена", text: $amendText)
                .keyboardType(.decimalPad)
            Button("Перенести") {
                guard let price = PriceInput(amendText).value else {
                    onError("Цена должна быть числом больше нуля")
                    return
                }
                Task {
                    if let error = await terminal.amend(order, price: price) { onError(error) } else { done += 1 }
                }
            }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text("\(order.symbol) · \(order.title) сейчас по \(order.price?.price ?? "—"). Объём не меняется.")
        }
    }
}
