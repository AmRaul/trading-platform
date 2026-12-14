import SwiftUI

/// Форма нового бота. Сверху вниз: монета и биржа → объём → выход → вход по сигналу → итог риска.
///
/// Защита:
/// - монета только из списка Bybit (без опечаток), пределы полей — как на сервере, ошибки видны сразу;
/// - итог риска считается на ходу: ордера, максимум позиции, маржа, убыток на стопе;
/// - перед созданием — подтверждение со сводкой, для реальной биржи ещё и Face ID;
/// - бот создаётся выключенным: торговать начнёт только после «Войти» / «Ждать сигнал» на его экране.
struct BotFormView: View {
    @State var draft: BotDraft
    /// Все боты — чтобы предупредить о дубле и пометить занятые монеты в списке.
    let existing: [TemplateBot]
    let onCreated: (Bot) -> Void

    @Environment(AppLock.self) private var lock
    @State private var accounts: [TradingAccount] = []
    @State private var bitgetSymbols: Set<String>?
    @State private var confirming = false
    @State private var isWorking = false
    @State private var errorText: String?
    @State private var showDetails = false

    var body: some View {
        Form {
            mainSection
            sizeSection
            if draft.botType == .straddle { straddleSection } else { exitSection }
            if draft.botType != .straddle { signalSection }
            riskSection
        }
        .navigationTitle(draft.templateName ?? "С нуля")
        .navigationBarTitleDisplayMode(.inline)
        .scrollDismissesKeyboard(.interactively)
        .toolbar {
            ToolbarItemGroup(placement: .keyboard) {
                Spacer()
                Button("Готово") { hideKeyboard() }
            }
        }
        .safeAreaInset(edge: .bottom) { createBar }
        .task { await loadAccounts() }
        .onChange(of: draft.symbol) { draft.autoName() }
        .onChange(of: draft.exchange) { pickDefaultAccount() ; Task { await loadBitgetSymbols() } }
        .confirmationDialog("Создать бота?", isPresented: $confirming, titleVisibility: .visible) {
            Button("Создать") { Task { await create() } }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text(confirmMessage)
        }
        .alert("Не получилось", isPresented: Binding(get: { errorText != nil }, set: { if !$0 { errorText = nil } })) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(errorText ?? "")
        }
        .sensoryFeedback(.error, trigger: errorText) { _, new in new != nil }
    }

    // MARK: - Монета, биржа, тип

    private var mainSection: some View {
        Section {
            NavigationLink {
                SymbolPicker(symbol: $draft.symbol, taken: takenSymbols)
            } label: {
                LabeledContent("Монета") {
                    Text(draft.symbol.isEmpty ? "Выбрать" : draft.symbol)
                        .foregroundStyle(draft.symbol.isEmpty ? Color.accentColor : .primary)
                        .fontWeight(draft.symbol.isEmpty ? .regular : .semibold)
                }
            }

            TextField("Стратегия (необязательно)", text: $draft.strategy)
                .onChange(of: draft.strategy) { draft.autoName() }
            LabeledContent("Название") {
                TextField("Название", text: Binding(get: { draft.name },
                                                    set: { draft.name = $0; draft.nameEdited = true }))
                    .multilineTextAlignment(.trailing)
            }

            Picker("Биржа", selection: $draft.exchange) {
                ForEach(BotDraft.Exchange.allCases) { Text($0.title).tag($0) }
            }
            .pickerStyle(.segmented)

            if draft.exchange != .paper {
                Picker("Счёт", selection: $draft.accountId) {
                    if draft.exchange == .cryptorg { Text("Без счёта").tag(Int?.none) }
                    else if draft.accountId == nil { Text("Выбрать").tag(Int?.none) }
                    ForEach(accountsForExchange) { a in
                        Text(a.testnet ? "\(a.name) · testnet" : a.name).tag(Int?.some(a.account_id))
                    }
                }
            }

            Picker("Тип", selection: Binding(get: { draft.botType }, set: { draft.setType($0) })) {
                ForEach(BotDraft.BotType.allCases) { Text($0.title).tag($0) }
            }
            .pickerStyle(.segmented)

            if draft.botType != .straddle {
                Picker("Направление", selection: $draft.side) {
                    Text("LONG").tag("LONG")
                    Text("SHORT").tag("SHORT")
                }
                .pickerStyle(.segmented)
            }
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                Text(draft.botType.hint)
                Text(exchangeNote)
            }
        }
    }

    private var exchangeNote: String {
        switch draft.exchange {
        case .paper: "Бумага: ордера не уходят на биржу, исполнение по живой цене Bybit, комиссия 0.055% вычитается из PnL."
        case .bitget: "Цены и сигналы — с Bybit, ордера — на Bitget (бот включит режим хеджа сам)."
        case .cryptorg: "Ордера — через Cryptorg; позиция видна по ключу Bybit «только чтение» счёта."
        case .bybit: "Ордера — прямо на Bybit."
        }
    }

    // MARK: - Объём и сетка

    private var sizeSection: some View {
        Section("Объём и сетка") {
            NumberRow(title: "Вход", value: $draft.entrySize, suffix: "USDT")
            Stepper(value: $draft.leverage, in: 1...125) {
                LabeledContent("Плечо", value: "×\(draft.leverage)")
            }
            Stepper(value: $draft.orderCount, in: 1...10) {
                LabeledContent(draft.botType == .straddle ? "Ордеров рабочей стороны" : "Ордеров (со входом)",
                               value: "\(draft.orderCount)")
            }
            NumberRow(title: draft.botType == .dca ? "Шаг усреднения" : "Шаг добора", value: $draft.stepPercent, suffix: "%")
            if draft.botType == .dca {
                NumberRow(title: "Множитель объёма", value: $draft.dcaMultiplier, suffix: "×")
                NumberRow(title: "Множитель шага", value: $draft.dcaMultiplierPrice, suffix: "×")
            } else {
                NumberRow(title: "Множитель добора", value: $draft.pyramidingMultiplier, suffix: "×")
            }
        }
    }

    // MARK: - Выход

    private var exitSection: some View {
        Section {
            Toggle("Стоп на первых ордерах", isOn: $draft.slEnabled)
            if draft.slEnabled {
                NumberRow(title: "Стоп", value: $draft.slInitial, suffix: "%")
            }
            NumberRow(title: "Тейк-профит", value: $draft.tpPercent, suffix: "%")
            Toggle("Трейлинг-стоп", isOn: $draft.useTrailing)
            if draft.useTrailing {
                NumberRow(title: "Трейлинг", value: $draft.trailingPercent, suffix: "%")
            }
            if draft.botType == .pyramiding {
                DisclosureGroup("Безубыток и стоп после доборов", isExpanded: $showDetails) {
                    Toggle("Безубыток на 2-м ордере", isOn: $draft.slBreakevenOnOrder2)
                    NumberRow(title: "Безубыток +", value: $draft.slBreakevenPlus, suffix: "%")
                    NumberRow(title: "Стоп после 3-го ордера", value: $draft.slAfterOrder3, suffix: "%")
                }
            }
            Toggle("Цикл (перезапуск после закрытия)", isOn: $draft.cycle)
        } header: {
            Text("Выход")
        } footer: {
            if draft.botType == .pyramiding {
                Text("Стоп защищает 1–2 ордер. Безубыток, стоп после 3-го и трейлинг работают отдельно.")
            }
        }
    }

    private var straddleSection: some View {
        Section {
            NumberRow(title: "Тейк-профит", value: $draft.tpPercent, suffix: "%")
            NumberRow(title: "Трейлинг", value: $draft.trailingPercent, suffix: "%")
            Stepper(value: $draft.phase2AfterSteps, in: 1...10) {
                LabeledContent("Фаза 2 через", value: "\(draft.phase2AfterSteps) шаг.")
            }
            NumberRow(title: "Стоп доборов", value: $draft.addStopSteps, suffix: "шага")
            Toggle("Стоп по времени", isOn: $draft.timeStopEnabled)
            if draft.timeStopEnabled {
                NumberRow(title: "Нет фазы 2 за", value: $draft.timeStopMinutes.asDouble, suffix: "мин", integer: true)
            }
            Stepper(value: $draft.maxRearms, in: 0...10) {
                LabeledContent("Перевзводов", value: "\(draft.maxRearms)")
            }
            Toggle("Цикл (перезапуск после закрытия)", isOn: $draft.cycle)
        } header: {
            Text("Straddle")
        } footer: {
            Text("Тейк 100% — без тейка. Фаза 2: минусовая сторона закрывается, дальше трейлинг. Стоп доборов: 1 — в точке запуска.")
        }
    }

    // MARK: - Вход по сигналу

    private var signalSection: some View {
        Section {
            Toggle("Вход по сигналу", isOn: $draft.signalEnabled)
            if draft.signalEnabled {
                Picker("Сигнал", selection: $draft.signalType) {
                    ForEach(BotDraft.SignalType.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                Picker("Таймфрейм", selection: $draft.timeframe) {
                    ForEach(BotDraft.signalTimeframes, id: \.self) { Text(Labels.timeframe($0)).tag($0) }
                }

                switch draft.signalType {
                case .mrc:
                    Stepper(value: $draft.entryBand, in: 1...3) {
                        LabeledContent("Полоса MRC", value: "\(draft.entryBand)")
                    }
                case .supertrend:
                    NumberRow(title: "Период ST", value: $draft.stPeriod.asDouble, integer: true)
                    NumberRow(title: "Множитель ST", value: $draft.stMult)
                case .donchian:
                    NumberRow(title: "Канал входа", value: $draft.donchianEntryDays.asDouble, suffix: "дн.", integer: true)
                    Picker("Выход", selection: $draft.donchianExitMode) {
                        Text("Канал").tag("channel")
                        Text("EMA дневок").tag("ema")
                    }
                    .pickerStyle(.segmented)
                    if draft.donchianExitMode == "ema" {
                        NumberRow(title: "EMA выхода", value: $draft.exitEmaPeriod.asDouble, suffix: "дн.", integer: true)
                    } else {
                        NumberRow(title: "Канал выхода", value: $draft.donchianExitDays.asDouble, suffix: "дн.", integer: true)
                    }
                    Toggle("Стоп от ATR и размер из риска", isOn: $draft.atrStopEnabled)
                    if draft.atrStopEnabled {
                        NumberRow(title: "Стоп", value: $draft.atrStopMult, suffix: "ATR")
                        NumberRow(title: "Период ATR", value: $draft.atrPeriod.asDouble, suffix: "дн.", integer: true)
                        NumberRow(title: "Риск на сделку", value: $draft.riskPerTrade, suffix: "USDT")
                    }
                }

                if draft.signalType != .donchian {
                    Toggle("Фильтр тренда EMA", isOn: $draft.trendEnabled)
                    if draft.trendEnabled {
                        NumberRow(title: "EMA", value: $draft.trendPeriod.asDouble, integer: true)
                        Picker("ТФ тренда", selection: $draft.trendTimeframe) {
                            ForEach(BotDraft.trendTimeframes, id: \.self) { Text(Labels.timeframe($0)).tag($0) }
                        }
                        .pickerStyle(.segmented)
                        Toggle("Быстрая EMA по направлению", isOn: $draft.trendFastEnabled)
                        if draft.trendFastEnabled {
                            NumberRow(title: "Быстрая EMA", value: $draft.trendFast.asDouble, integer: true)
                        }
                    }
                }
            }
        } header: {
            Text("Вход")
        } footer: {
            Text(signalNote)
        }
    }

    private var signalNote: String {
        guard draft.signalEnabled else { return "Без сигнала бот входит по кнопке «Войти» или по лимитной цене." }
        let tf = Labels.timeframe(draft.timeframe)
        let dir = draft.side == "LONG" ? "выше" : "ниже"
        let trend = draft.trendEnabled ? ", только когда цена \(dir) EMA\(draft.trendPeriod) на \(Labels.timeframe(draft.trendTimeframe))" : ""
        return switch draft.signalType {
        case .mrc: "Вход, когда закрытие \(tf) в полосе MRC \(draft.entryBand)\(trend)."
        case .supertrend: "Вход на развороте Supertrend \(draft.stPeriod)/\(draft.stMult.formatted()) на \(tf) в сторону сделки\(trend)."
        case .donchian: "Вход на пробое \(draft.donchianEntryDays)-дневного канала, проверка на закрытии \(tf)."
        }
    }

    // MARK: - Итог риска

    private var riskSection: some View {
        Section {
            LabeledContent("Ордера") {
                Text(draft.orderSizes.map { $0.formatted(.number.precision(.fractionLength(0...1))) }.joined(separator: " → "))
                    .monospacedDigit()
                    .lineLimit(2)
                    .multilineTextAlignment(.trailing)
            }
            LabeledContent("Макс. позиция", value: draft.maxPosition.usdt)
            LabeledContent("Маржа при ×\(draft.leverage)", value: draft.maxMargin.usdt)
            if let loss = draft.firstStopLoss {
                LabeledContent("Убыток на стопе 1-го ордера") {
                    Text("−\(loss.usdt)").foregroundStyle(.red)
                }
            }
            if draft.botType == .dca {
                LabeledContent("Последний ордер от входа", value: "\(draft.dcaDepthPercent.formatted(.number.precision(.fractionLength(1))))%")
            }

            ForEach(allWarnings, id: \.self) { w in
                Label(w, systemImage: "exclamationmark.triangle.fill")
                    .font(.footnote)
                    .foregroundStyle(.orange)
            }
            ForEach(draft.problems, id: \.self) { p in
                Label(p, systemImage: "xmark.octagon.fill")
                    .font(.footnote)
                    .foregroundStyle(.red)
            }
        } header: {
            Text("Итог")
        } footer: {
            Text("Комиссии не учтены.")
        }
    }

    /// Предупреждения черновика + то, что видно только здесь: дубль и монета, которой нет на Bitget.
    private var allWarnings: [String] {
        var out = draft.warnings
        if let twin = existing.first(where: { $0.symbol == draft.symbol && $0.exchange == draft.exchange.rawValue
                                               && $0.strategy == draft.strategy.trimmingCharacters(in: .whitespaces) }) {
            out.insert("Такой бот уже есть: «\(twin.name)»", at: 0)
        }
        if draft.exchange == .bitget, let bitgetSymbols, !draft.symbol.isEmpty, !bitgetSymbols.contains(draft.symbol) {
            out.insert("\(draft.symbol) нет на Bitget — ордера не пройдут", at: 0)
        }
        return out
    }

    // MARK: - Создание

    private var createBar: some View {
        VStack(spacing: 6) {
            Button {
                hideKeyboard()
                confirming = true
            } label: {
                Text(draft.problems.isEmpty ? "Создать бота" : "Исправь: \(draft.problems[0])")
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
            }
            .buttonStyle(PrimaryButtonStyle(isLoading: isWorking))
            .disabled(!draft.problems.isEmpty || isWorking)
            .opacity(draft.problems.isEmpty ? 1 : 0.5)

            Text(draft.exchange.isReal
                 ? "Бот создаётся выключенным · подтверждение через \(lock.biometryName)"
                 : "Бот создаётся выключенным")
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .padding(.horizontal, 16)
        .padding(.top, 8)
        .padding(.bottom, 4)
        .background(.bar)
    }

    private var confirmMessage: String {
        let side = draft.botType == .straddle ? "LONG + SHORT" : draft.side
        let account = accountsForExchange.first { $0.account_id == draft.accountId }?.name
        var lines = [
            draft.name,
            "\(draft.exchange.title)\(account.map { " · \($0)" } ?? "") · \(side) · \(draft.botType.title)",
            "Вход \(draft.entrySize.usdt) ×\(draft.leverage), до \(draft.orderCount) орд., макс. позиция \(draft.maxPosition.usdt)",
        ]
        if let loss = draft.firstStopLoss { lines.append("Стоп \(draft.slInitial.formatted())% ≈ −\(loss.usdt)") }
        if !allWarnings.isEmpty { lines.append("⚠️ " + allWarnings.joined(separator: "\n⚠️ ")) }
        lines.append("Бот создаётся выключенным: в сделку войдёт только после «Войти» или «Ждать сигнал» на его экране.")
        return lines.joined(separator: "\n")
    }

    private func create() async {
        guard draft.problems.isEmpty, !isWorking else { return }   // от двойного нажатия
        if draft.exchange.isReal {
            guard await AppLock.authenticate(reason: "Создать бота \(draft.name) на \(draft.exchange.title)") else { return }
        }
        isWorking = true
        defer { isWorking = false }
        do {
            let bot: Bot = try await APIClient.shared.post("/api/bots/", body: draft.payload)
            onCreated(bot)
        } catch {
            errorText = error.localizedDescription
        }
    }

    // MARK: - Данные

    private var accountsForExchange: [TradingAccount] {
        accounts.filter { $0.exchange == draft.exchange.rawValue }
    }

    private var takenSymbols: Set<String> {
        let strategy = draft.strategy.trimmingCharacters(in: .whitespaces)
        return Set(existing.filter { $0.strategy == strategy && $0.exchange == draft.exchange.rawValue }.map(\.symbol))
    }

    private func loadAccounts() async {
        if accounts.isEmpty, let list: [TradingAccount] = try? await APIClient.shared.get("/api/terminal/accounts") {
            accounts = list
        }
        guard !accounts.isEmpty else { return }    // не загрузились — счёт шаблона не трогаем
        // счёт шаблона мог быть удалён — тогда берём первый
        if let id = draft.accountId, !accountsForExchange.contains(where: { $0.account_id == id }) {
            draft.accountId = nil
        }
        pickDefaultAccount()
        await loadBitgetSymbols()
    }

    /// Сменили биржу — счёт другой биржи не годится: берём первый счёт новой.
    private func pickDefaultAccount() {
        if draft.exchange == .paper { draft.accountId = nil; return }
        if let id = draft.accountId, accountsForExchange.contains(where: { $0.account_id == id }) { return }
        draft.accountId = accountsForExchange.first?.account_id
    }

    private func loadBitgetSymbols() async {
        guard draft.exchange == .bitget, bitgetSymbols == nil else { return }
        if let list = try? await SymbolCache.bitget() { bitgetSymbols = Set(list.map(\.symbol)) }
    }

    private func hideKeyboard() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
    }
}
