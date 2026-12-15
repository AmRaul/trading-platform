import SwiftUI

/// Строка монеты: название (тап — выбор), последняя цена, изменение за сутки.
struct SymbolBar: View {
    let exchange: String
    @Environment(TerminalStore.self) private var terminal
    @State private var picking = false
    @State private var screener = false

    var body: some View {
        @Bindable var terminal = terminal
        HStack(alignment: .firstTextBaseline) {
            Button { picking = true } label: {
                HStack(spacing: 4) {
                    Text(terminal.symbol).font(.title3.weight(.bold))
                    Image(systemName: "chevron.down").font(.caption.weight(.bold)).foregroundStyle(.secondary)
                }
            }
            .buttonStyle(.plain)
            Button { screener = true } label: { Image(systemName: "flame") }
                .buttonStyle(.borderless)
                .padding(.leading, 6)
            Spacer()
            if let ticker = terminal.ticker {
                VStack(alignment: .trailing, spacing: 0) {
                    Text(ticker.last.price)
                        .font(.title3.weight(.semibold))
                        .monospacedDigit()
                        .contentTransition(.numericText())
                    if let change = ticker.changePercent {
                        Text(change.formatted(.number.precision(.fractionLength(2)).sign(strategy: .always())) + " %")
                            .font(.caption)
                            .monospacedDigit()
                            .foregroundStyle(change.pnlColor)
                    }
                }
            } else {
                ProgressView()
            }
        }
        .sheet(isPresented: $picking) {
            NavigationStack {
                SymbolPicker(symbol: $terminal.symbol, taken: [], exchange: exchange == "bitget" ? "bitget" : "bybit")
            }
        }
        .sheet(isPresented: $screener) {
            // скринер считает по Bybit; для счёта Bitget монета может там не торговаться — тогда не будет цены
            ScreenerView { terminal.symbol = $0 }
        }
    }
}

// MARK: - Форма

/// Форма ордера, как в приложении биржи: слева поля, справа стакан.
/// Long/Short, рынок/лимит, сумма (или % доступного), плечо, TP/SL.
/// Кнопка открывает подтверждение со сводкой — ордер уходит только оттуда.
struct OrderForm: View {
    let account: TradingAccount
    /// После отправки: true — лимитный (смотреть в «Ордерах»), false — рыночный (в «Позициях»).
    let onPlaced: (_ isLimit: Bool) -> Void

    @Environment(TerminalStore.self) private var terminal
    @State private var draft = OrderDraft(leverage: UserDefaults.standard.object(forKey: "terminalLeverage") as? Int ?? 5)
    @State private var amountText = ""
    @State private var pending: PendingOrder?

    private var last: Double? { terminal.ticker?.symbol == terminal.symbol ? terminal.ticker?.last : nil }
    private var available: Double? { terminal.state?.balance?.available }
    private var problems: [String] { draft.problems(last: last) }
    private var managingBot: TerminalState.Managed? { terminal.state?.bot(managing: terminal.symbol, side: draft.side) }
    /// Уже открытая позиция этой монеты и стороны — новый ордер её увеличит.
    private var position: TerminalPosition? {
        terminal.state?.positions.first { $0.symbol == terminal.symbol && $0.side == draft.side }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            SymbolBar(exchange: account.exchange)
            TerminalChart(account: account, draftLimit: draft.isLimit ? draft.limitPrice.value : nil,
                          draftSide: draft.side, onTap: chartPick)
            HStack(alignment: .top, spacing: 12) {
                fields
                    .frame(maxWidth: .infinity)
                OrderBookView(feed: terminal.feed, onPick: bookPick)
                    .frame(width: 148)
            }
            messages
            submitButton
        }
        .card()
        .onChange(of: terminal.symbol, initial: true) { useLeverageOfPosition() }
        .onChange(of: draft.leverage) { _, v in UserDefaults.standard.set(v, forKey: "terminalLeverage") }
        .onChange(of: account.id) { if !account.caps.limit { draft.isLimit = false } }
        .sheet(item: $pending) { order in
            OrderConfirmSheet(order: order) { isLimit in
                draft.amount = 0      // чтобы случайно не повторить тот же ордер
                amountText = ""
                draft.slText = ""
                draft.tpText = ""
                onPlaced(isLimit)
            }
        }
    }

    private var fields: some View {
        VStack(alignment: .leading, spacing: 10) {
            sidePicker
            if account.caps.limit {
                Picker("Тип", selection: $draft.isLimit) {
                    Text("Рынок").tag(false)
                    Text("Лимит").tag(true)
                }
                .pickerStyle(.segmented)
            }
            if draft.isLimit {
                FieldBox(title: "Цена", text: $draft.priceText, invalid: draft.limitPrice == .invalid)
            }
            amountRows
            leverageRow
            stopsRows
        }
    }

    /// Тап по графику — та же подстановка, но цена под пальцем произвольная: округляем до шага цены монеты
    /// (сколько знаков у цен в стакане).
    private var chartPick: ((Double) -> Void)? {
        guard let pick = bookPick else { return nil }
        let feed = terminal.feed
        let levels = Array(feed.bids.prefix(20)) + Array(feed.asks.prefix(20))
        guard !levels.isEmpty else { return pick }   // стакана ещё нет — шаг цены не знаем, не округляем
        let decimals = OrderBookView.observedDecimals(levels)
        return { price in
            let factor = pow(10, Double(decimals))
            pick((price * factor).rounded() / factor)
        }
    }

    /// Тап по цене в стакане — лимитный ордер по этой цене. Биржа без лимитов (Cryptorg) — тап не работает.
    private var bookPick: ((Double) -> Void)? {
        guard account.caps.limit else { return nil }
        return { price in
            draft.isLimit = true
            draft.priceText = price.plain
        }
    }

    private var sidePicker: some View {
        HStack(spacing: 6) {
            sideButton("Long", isLong: true, color: .profit)
            sideButton("Short", isLong: false, color: .loss)
        }
        .sensoryFeedback(.selection, trigger: draft.isLong)
    }

    private func sideButton(_ title: String, isLong: Bool, color: Color) -> some View {
        let selected = draft.isLong == isLong
        return Button { draft.isLong = isLong } label: {
            Text(title)
                .font(.subheadline.weight(.bold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
                .foregroundStyle(selected ? .white : .secondary)
                .background(selected ? color : Color(.tertiarySystemFill), in: .rect(cornerRadius: 10))
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private var amountRows: some View {
        FieldBox(title: "Сумма", text: $amountText, suffix: "USDT", invalid: PriceInput(amountText) == .invalid)
            .onChange(of: amountText) { _, text in draft.amount = PriceInput(text).value ?? 0 }
        if let available, available > 0 {
            Slider(value: percentBinding(available), in: 0...1, step: 0.05)
            HStack(spacing: 4) {
                ForEach([0.25, 0.5, 0.75, 1.0], id: \.self) { p in
                    Button("\(Int(p * 100))%") {
                        setAmount(OrderDraft.amount(percent: p, available: available, leverage: draft.leverage))
                    }
                    .font(.caption2.weight(.semibold))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 5)
                    .background(Color(.tertiarySystemFill), in: .capsule)
                    .buttonStyle(.plain)
                }
            }
        }
        VStack(alignment: .leading, spacing: 1) {
            Text("Маржа \(draft.margin.usdt)")
            if let qty = draft.quantity(last: last) {
                Text("≈ \(qty.formatted(.number.precision(.significantDigits(1...6)))) \(base)")
            }
        }
        .font(.caption2)
        .foregroundStyle(.secondary)
        .monospacedDigit()
    }

    private var base: String {
        terminal.symbol.hasSuffix("USDT") ? String(terminal.symbol.dropLast(4)) : terminal.symbol
    }

    /// Ползунок — доля доступного с учётом плеча; двигаешь — меняется сумма.
    private func percentBinding(_ available: Double) -> Binding<Double> {
        Binding(get: { min(1, draft.amount / (available * Double(draft.leverage))) },
                set: { setAmount(OrderDraft.amount(percent: $0, available: available, leverage: draft.leverage)) })
    }

    private func setAmount(_ value: Double) {
        draft.amount = value
        amountText = value > 0 ? value.plain : ""
    }

    @ViewBuilder
    private var leverageRow: some View {
        HStack {
            Text("Плечо").font(.caption).foregroundStyle(.secondary)
            Spacer()
            Button { draft.leverage = max(1, draft.leverage - 1) } label: { Image(systemName: "minus") }
                .disabled(draft.leverage <= 1)
            Text("×\(draft.leverage)")
                .font(.subheadline.weight(.semibold))
                .monospacedDigit()
                .frame(minWidth: 34)
            Button { draft.leverage = min(OrderDraft.maxLeverage, draft.leverage + 1) } label: { Image(systemName: "plus") }
                .disabled(draft.leverage >= OrderDraft.maxLeverage)
        }
        .buttonStyle(.borderless)
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .background(Color(.tertiarySystemFill), in: .rect(cornerRadius: 10))
        .sensoryFeedback(.selection, trigger: draft.leverage)
        if let lev = position?.leverage, lev != "\(draft.leverage)" {
            Text("У позиции ×\(lev) — биржа поменяет на ×\(draft.leverage) для всей позиции")
                .font(.caption2)
                .foregroundStyle(.warning)
        }
    }

    @ViewBuilder
    private var stopsRows: some View {
        Toggle("TP / SL", isOn: $draft.withStops)
            .font(.subheadline)
        if draft.withStops {
            stopField("Стоп-лосс", text: $draft.slText, input: draft.stopLoss)
            stopField("Тейк-профит", text: $draft.tpText, input: draft.takeProfit)
        }
    }

    private func stopField(_ title: String, text: Binding<String>, input: PriceInput) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            FieldBox(title: title, text: text, placeholder: "нет", invalid: input == .invalid)
            if let result = draft.result(at: input.value, last: last) {
                Text("Результат \(result.signedUsdt)")
                    .font(.caption2)
                    .foregroundStyle(result.pnlColor)
            }
        }
    }

    @ViewBuilder
    private var messages: some View {
        if let bot = managingBot {
            Label("\(terminal.symbol) \(draft.side) ведёт бот «\(bot.name)» — ручной ордер сервер не пустит",
                  systemImage: "cpu")
                .font(.footnote)
                .foregroundStyle(.warning)
        }
        // ошибки показываем, когда уже начали заполнять: пустая форма — не ошибка
        if draft.amount > 0 || !amountText.isEmpty {
            ForEach(problems, id: \.self) { p in
                Label(p, systemImage: "xmark.octagon").font(.footnote).foregroundStyle(.danger)
            }
            ForEach(draft.warnings(available: available), id: \.self) { w in
                Label(w, systemImage: "exclamationmark.triangle").font(.footnote).foregroundStyle(.warning)
            }
        }
    }

    private var submitButton: some View {
        Button {
            guard let last else { return }
            pending = PendingOrder(draft: draft, last: last, account: account, symbol: terminal.symbol,
                                   position: position)
        } label: {
            Text(draft.isLong ? "Открыть Long" : "Открыть Short")
                .font(.headline)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 12)
                .foregroundStyle(.white)
                .background(draft.isLong ? Color.profit : Color.loss, in: .rect(cornerRadius: 12))
        }
        .buttonStyle(.plain)
        .opacity(canSubmit ? 1 : 0.4)
        .disabled(!canSubmit)
    }

    private var canSubmit: Bool {
        problems.isEmpty && managingBot == nil && last != nil && !terminal.isWorking
    }

    /// Монета с открытой позицией — берём её плечо, чтобы добор не менял плечо незаметно.
    private func useLeverageOfPosition() {
        if let lev = position?.leverage.flatMap({ Double($0) }), lev >= 1 {
            draft.leverage = min(Int(lev), OrderDraft.maxLeverage)
        }
    }
}

/// Поле узкой колонки: подпись сверху, число справа, суффикс. Не число — красным.
private struct FieldBox: View {
    let title: String
    @Binding var text: String
    var suffix = ""
    var placeholder = "0"
    var invalid = false

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title).font(.caption2).foregroundStyle(.secondary)
            HStack(spacing: 4) {
                TextField(placeholder, text: $text)
                    .keyboardType(.decimalPad)
                    .monospacedDigit()
                    .foregroundStyle(invalid ? .danger : .primary)
                if !suffix.isEmpty {
                    Text(suffix).font(.caption).foregroundStyle(.secondary)
                }
            }
            .font(.subheadline.weight(.semibold))
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(Color(.tertiarySystemFill), in: .rect(cornerRadius: 10))
    }
}

// MARK: - Подтверждение

/// Снимок формы на момент нажатия: подтверждаем ровно то, что увидели.
/// Тело запроса с client_id собрано один раз — повтор после ошибки уйдёт с тем же id.
struct PendingOrder: Identifiable {
    let draft: OrderDraft
    let last: Double
    let account: TradingAccount
    let symbol: String
    let position: TerminalPosition?
    let body: OrderBody

    var id: String { body.client_id }

    init(draft: OrderDraft, last: Double, account: TradingAccount, symbol: String, position: TerminalPosition?) {
        self.draft = draft
        self.last = last
        self.account = account
        self.symbol = symbol
        self.position = position
        body = draft.body(symbol: symbol, clientId: UUID().uuidString.lowercased())
    }
}

struct OrderConfirmSheet: View {
    let order: PendingOrder
    let onPlaced: (_ isLimit: Bool) -> Void

    @Environment(TerminalStore.self) private var terminal
    @Environment(\.dismiss) private var dismiss
    @State private var error: String?
    @State private var done = 0

    private var d: OrderDraft { order.draft }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    row("Счёт", "\(order.account.exchange.capitalized) · \(order.account.name)")
                    row("Тип", d.isLimit ? "Лимит по \(order.body.price?.price ?? "—")" : "По рынку ≈ \(order.last.price)")
                    row("Сумма", order.body.amount_usdt.usdt)
                    row("Плечо · маржа", "×\(d.leverage) · \(d.margin.usdt)")
                    if let qty = d.quantity(last: order.last) {
                        row("Количество", "≈ \(qty.formatted(.number.precision(.significantDigits(1...6))))")
                    }
                } header: {
                    HStack(spacing: 6) {
                        Text(order.symbol)
                        SideBadge(side: d.side)
                        if order.account.testnet { Text("TESTNET").foregroundStyle(.warning) }
                    }
                }

                Section("Защита") {
                    stopRow("Стоп-лосс", d.stopLoss.value)
                    stopRow("Тейк-профит", d.takeProfit.value)
                }

                if let position = order.position {
                    Section {
                        Label("Добавится к открытой позиции \(position.side) на \(position.value_usdt.usdt)",
                              systemImage: "plus.circle")
                            .font(.footnote)
                        if order.body.stop_loss != nil || order.body.take_profit != nil {
                            Label("SL/TP заменят текущие у всей позиции", systemImage: "info.circle")
                                .font(.footnote)
                        }
                    }
                }

                if let error {
                    Section {
                        Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.danger)
                    } footer: {
                        Text("Повтор уйдёт с тем же номером ордера — если первый всё же дошёл, биржа второй отклонит.")
                    }
                }
            }
            .navigationTitle(d.isLong ? "Открыть Long" : "Открыть Short")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Отмена") { dismiss() }
                }
            }
            .safeAreaInset(edge: .bottom) { confirmButton }
            .sensoryFeedback(.success, trigger: done)
            .interactiveDismissDisabled(terminal.isWorking)
        }
        .presentationDetents([.large])
    }

    private var confirmButton: some View {
        Button {
            Task { await send() }
        } label: {
            Group {
                if terminal.isWorking { ProgressView().tint(.white) }
                else { Text(error == nil ? "Подтвердить" : "Повторить") }
            }
            .font(.headline)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 14)
            .foregroundStyle(.white)
            .background(d.isLong ? Color.profit : Color.loss, in: .rect(cornerRadius: 14))
        }
        .buttonStyle(.plain)
        .disabled(terminal.isWorking)
        .padding()
    }

    private func send() async {
        error = nil
        if let message = await terminal.place(order.body) {
            error = message
        } else {
            done += 1
            onPlaced(d.isLimit)
            dismiss()
        }
    }

    private func row(_ title: String, _ value: String) -> some View {
        LabeledContent(title) { Text(value).monospacedDigit() }
    }

    @ViewBuilder
    private func stopRow(_ title: String, _ price: Double?) -> some View {
        if let price {
            let result = d.result(at: price, last: order.last) ?? 0
            LabeledContent(title) {
                VStack(alignment: .trailing, spacing: 0) {
                    Text(price.price).monospacedDigit()
                    Text(result.signedUsdt).font(.caption).foregroundStyle(result.pnlColor)
                }
            }
        } else {
            LabeledContent(title) { Text("нет").foregroundStyle(title == "Стоп-лосс" ? .warning : .secondary) }
        }
    }
}
