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
    let onCreated: (Bot) -> Void

    @Environment(AppLock.self) private var lock
    @Environment(DataStore.self) private var store
    @State private var bitgetSymbols: Set<String>?
    @State private var confirming = false
    @State private var isWorking = false
    @State private var errorText: String?

    var body: some View {
        Form {
            mainSection
            SizeSection(draft: $draft)
            if draft.botType == .straddle { StraddleSection(draft: $draft) } else { ExitSection(draft: $draft) }
            if draft.botType != .straddle { SignalSection(draft: $draft) }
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
                    Text("−\(loss.usdt)").foregroundStyle(.loss)
                }
            }
            if draft.botType == .dca {
                LabeledContent("Последний ордер от входа", value: "\(draft.dcaDepthPercent.formatted(.number.precision(.fractionLength(1))))%")
            }

            ForEach(allWarnings, id: \.self) { w in
                Label(w, systemImage: "exclamationmark.triangle.fill")
                    .font(.footnote)
                    .foregroundStyle(.warning)
            }
            ForEach(draft.problems, id: \.self) { p in
                Label(p, systemImage: "xmark.octagon.fill")
                    .font(.footnote)
                    .foregroundStyle(.danger)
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
        if let twin = store.templates.first(where: { $0.symbol == draft.symbol && $0.exchange == draft.exchange.rawValue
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
        (store.accounts ?? []).filter { $0.exchange == draft.exchange.rawValue }
    }

    private var takenSymbols: Set<String> {
        let strategy = draft.strategy.trimmingCharacters(in: .whitespaces)
        return Set(store.templates.filter { $0.strategy == strategy && $0.exchange == draft.exchange.rawValue }.map(\.symbol))
    }

    private func loadAccounts() async {
        await store.loadAccounts()
        guard store.accounts != nil else { return }    // не загрузились — счёт шаблона не трогаем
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
