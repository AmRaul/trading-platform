import SwiftUI

/// Вкладка «Торговля» — терминал ручной торговли, как в приложении биржи.
/// Счёт и баланс, форма ордера, позиции и ордера — открыть, закрыть, отменить, поставить SL/TP.
///
/// Безопасность:
/// - вход через Face ID; свернули приложение — спросит снова;
/// - каждое действие — через подтверждение;
/// - позиции ботов руками не трогаем: только «Закрыть через бота» (сервер тоже не даст, ответ 409).
struct TerminalView: View {
    @Environment(DataStore.self) private var store
    @Environment(TerminalStore.self) private var terminal
    @Environment(LiveUpdates.self) private var live
    @Environment(\.scenePhase) private var scenePhase

    enum Section: String, CaseIterable { case positions = "Позиции", orders = "Ордера", history = "История", journal = "Журнал" }

    @State private var section: Section = .positions
    @State private var isVisible = false
    @State private var errorText: String?
    @State private var creatingBot = false
    @State private var createdText: String?

    /// Опрос счёта — только пока экран на виду, доступ открыт и приложение не свёрнуто.
    private var shouldPoll: Bool { (isVisible || terminal.chartFullscreen) && terminal.isUnlocked && scenePhase == .active }

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Торговля")
                .toolbar {
                    if terminal.isUnlocked, let accounts = store.accounts, !accounts.isEmpty {
                        ToolbarItem(placement: .topBarTrailing) { accountMenu(accounts) }
                    }
                    if terminal.isUnlocked {
                        ToolbarItem(placement: .topBarLeading) {
                            Button("Бот", systemImage: "plus") { creatingBot = true }
                                .labelStyle(.titleAndIcon)
                        }
                    }
                }
        }
        // бот на монету терминала; счёт терминала — для «С нуля», у стратегий своя биржа
        .sheet(isPresented: $creatingBot) {
            NewBotView(onCreated: { bot in
                creatingBot = false
                Task {
                    await store.loadBots()   // состояние после запуска
                    let state = store.bot(id: bot.id)?.state ?? bot.state
                    createdText = "«\(bot.name)» \(Self.launchText(state)). Он в списке ботов."
                }
            }, symbol: terminal.symbol, account: store.accounts.flatMap { terminal.account(in: $0) })
        }
        .alert("Бот создан", isPresented: Binding(get: { createdText != nil }, set: { if !$0 { createdText = nil } })) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(createdText ?? "")
        }
        .onAppear { isVisible = true }
        .onDisappear { isVisible = false }
        .onChange(of: shouldPoll, initial: true) { _, on in
            if on { terminal.startPolling() } else { terminal.stopPolling() }
        }
        // личный поток биржи по счёту — только пока терминал на виду (сервер закроет его через минуту)
        .onChange(of: shouldPoll ? terminal.accountKey : nil, initial: true) { _, key in live.watchAccount(key) }
        .onChange(of: live.accountVersion) { Task { await terminal.refresh() } }
        .onChange(of: live.accountLive, initial: true) { _, on in terminal.streamLive = on }
        .task(id: terminal.isUnlocked) {
            guard terminal.isUnlocked else { return }
            await store.loadAccounts()
            if let accounts = store.accounts, terminal.account(in: accounts)?.id != terminal.accountKey {
                terminal.accountKey = terminal.account(in: accounts)?.id   // выбранного счёта больше нет — первый
            }
            if store.bots == nil { await store.loadBots() }   // для «Закрыть через бота»
        }
        .alert("Не получилось", isPresented: hasError) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(errorText ?? "")
        }
    }

    private static func launchText(_ state: String) -> String {
        switch state {
        case "IDLE": "создан"   // запуск мог ещё не дойти до trader — не утверждаем, что не запущен
        case "SIGNAL": "ждёт сигнал"
        case "WAITING": "ждёт лимитную цену"
        default: "вошёл в позицию"
        }
    }

    // MARK: - Состояния экрана

    @ViewBuilder
    private var content: some View {
        if !terminal.isUnlocked {
            LockedTrading()
        } else if let accounts = store.accounts {
            if let account = terminal.account(in: accounts) {
                accountScreen(account)
            } else {
                ContentUnavailableView("Нет счетов", systemImage: "building.columns",
                                       description: Text("Подключите ключ биржи на сайте: Exchange Accounts."))
            }
        } else {
            Color.clear.loadState(isLoading: store.accountsError == nil, error: store.accountsError) {
                await store.loadAccounts(force: true)
            }
        }
    }

    private func accountScreen(_ account: TradingAccount) -> some View {
        ScrollViewReader { scroll in
        ScrollView {
            VStack(spacing: 12) {
                BalanceHeader(account: account, state: terminal.liveState, error: terminal.error)
                    .id("top")

                OrderForm(account: account) { isLimit in
                    withAnimation { section = isLimit ? .orders : .positions }
                }

                Picker("Раздел", selection: $section) {
                    ForEach(Section.allCases, id: \.self) { s in
                        Text("\(s.rawValue) \(count(s))").tag(s)
                    }
                }
                .pickerStyle(.segmented)

                if let state = terminal.liveState {
                    switch section {
                    case .positions: positions(state, account: account)
                    case .orders: orders(state, account: account)
                    case .history: HistoryList(accountKey: terminal.accountKey) { open($0, scroll) }
                    case .journal: JournalList(accountKey: terminal.accountKey) { open($0, scroll) }
                    }
                } else if terminal.error == nil {
                    ProgressView().padding(.top, 40)
                }
            }
            .padding(.horizontal)
            .padding(.bottom, 24)
        }
        .refreshable { await terminal.refresh() }
        .disabled(terminal.isWorking)
        }
    }

    /// Монета из истории или журнала — в терминал: график и форма на неё, экран наверх.
    /// Раздел остаётся тем же — вернуться к списку можно, просто пролистав вниз.
    private func open(_ symbol: String, _ scroll: ScrollViewProxy) {
        terminal.symbol = symbol
        withAnimation { scroll.scrollTo("top", anchor: .top) }
    }

    private func count(_ s: Section) -> String {
        guard let state = terminal.state, s == .positions || s == .orders else { return "" }
        let n = s == .positions ? state.positions.count : state.orders.count
        return n > 0 ? "· \(n)" : ""
    }

    @ViewBuilder
    private func positions(_ state: TerminalState, account: TradingAccount) -> some View {
        if state.positions.isEmpty {
            EmptyHint(text: "Открытых позиций нет", icon: "tray")
        }
        ForEach(state.positions) { position in
            TerminalPositionCard(position: position, caps: account.caps,
                         bot: position.bot.flatMap { store.bot(id: $0.bot_id) },
                         onError: { errorText = $0 })
        }
    }

    @ViewBuilder
    private func orders(_ state: TerminalState, account: TradingAccount) -> some View {
        if let error = state.orders_error {
            Label(error, systemImage: "exclamationmark.triangle")
                .font(.footnote)
                .foregroundStyle(.warning)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        if state.orders.isEmpty && state.orders_error == nil {
            EmptyHint(text: account.caps.limit ? "Активных ордеров нет" : "У \(account.exchange.capitalized) только рыночные ордера",
                      icon: "list.bullet")
        }
        ForEach(state.orders) { order in
            TerminalOrderCard(order: order, canCancel: account.caps.cancel, canAmend: account.caps.amend,
                              onError: { errorText = $0 })
        }
    }

    // MARK: - Выбор счёта

    private func accountMenu(_ accounts: [TradingAccount]) -> some View {
        Menu {
            Picker("Счёт", selection: Binding(get: { terminal.account(in: accounts)?.id },
                                             set: { terminal.accountKey = $0 })) {
                ForEach(accounts) { account in
                    Text("\(account.exchange.capitalized) · \(account.name)\(account.testnet ? " · testnet" : "")")
                        .tag(Optional(account.id))
                }
            }
        } label: {
            Label("Счёт", systemImage: "building.columns")
        }
    }

    private var hasError: Binding<Bool> {
        Binding(get: { errorText != nil }, set: { if !$0 { errorText = nil } })
    }
}

/// Экран до Face ID: сразу спрашивает, кнопка — если отменили.
private struct LockedTrading: View {
    @Environment(TerminalStore.self) private var terminal
    @Environment(AppLock.self) private var lock

    var body: some View {
        ContentUnavailableView {
            Label("Торговля закрыта", systemImage: lock.biometryIcon)
        } description: {
            Text("Здесь сделки на реальные деньги — откройте через \(lock.biometryName).")
        } actions: {
            Button("Открыть") { Task { await terminal.unlock() } }
                .buttonStyle(.glassProminent)
        }
        // приложение само ещё заблокировано — не спрашиваем второй раз поверх
        .task { if !lock.isLocked { await terminal.unlock() } }
    }
}

private struct EmptyHint: View {
    let text: String
    let icon: String

    var body: some View {
        Label(text, systemImage: icon)
            .font(.subheadline)
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 32)
    }
}
