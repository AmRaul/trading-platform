import SwiftUI

/// Список ботов как на сайте: вкладки по биржам, внутри — группы по стратегии.
struct BotsView: View {
    @Environment(LiveUpdates.self) private var live
    @Environment(DataStore.self) private var store
    private var bots: [Bot]? { store.bots }

    @AppStorage("botsExchangeTab") private var tab: ExchangeTab = .all   // запоминается между запусками
    /// Свёрнутые группы — имена через перевод строки (AppStorage не хранит Set)
    @AppStorage("botsCollapsedGroups") private var collapsedRaw = ""
    private var collapsed: Set<String> { Set(collapsedRaw.split(separator: "\n").map(String.init)) }
    @State private var search = ""
    @State private var status: StatusFilter = .all
    @State private var side: SideFilter = .all
    @State private var sort: BotSortOrder = .openPnl
    @State private var path: [Int] = []          // открытые экраны ботов (id) — чтобы показать только что созданного
    @State private var creating = false

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if let bots {
                    let inTab = bots.filter { tab.matches($0) }
                    let shown = filtered(inTab)

                    Section {
                        VStack(spacing: 12) {
                            Picker("Биржа", selection: $tab) {
                                ForEach(ExchangeTab.allCases) { Text($0.title).tag($0) }
                            }
                            .pickerStyle(.segmented)
                            if search.isEmpty { TotalsCard(bots: inTab, tab: tab, live: live) }
                        }
                    }
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets())

                    ForEach(BotGroup.make(from: shown)) { group in
                        // при поиске группы раскрыты — иначе найденное спрячется
                        let isOpen = !search.isEmpty || !collapsed.contains(group.name)
                        Section {
                            if isOpen { ForEach(group.bots) { bot in
                                NavigationLink(value: bot.id) {
                                    BotRow(bot: bot, title: group.title(for: bot), showExchange: tab == .all,
                                           openPnl: live.unrealizedPnl(of: bot))
                                }
                            } }
                        } header: {
                            Button {
                                toggle(group.name)
                            } label: {
                                GroupHeader(group: group, isOpen: isOpen, openPnl: group.bots.compactMap(live.unrealizedPnl).reduce(0, +))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }
            .listSectionSpacing(.compact)
            .navigationTitle("Боты")
            .searchable(text: $search, prompt: "Монета или стратегия")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { LiveBadge() }
                filterMenu
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Новый бот", systemImage: "plus") { creating = true }
                }
            }
            .sheet(isPresented: $creating) {
                NewBotView { bot in
                    creating = false
                    Task {
                        await load()
                        path = [bot.id]      // сразу на экран нового бота: там «Войти» / «Ждать сигнал»
                    }
                }
            }
            .navigationDestination(for: Int.self) { id in
                if let bot = store.bot(id: id) {
                    BotDetailView(bot: bot)
                }
            }
            .refreshable { await load() }
            .task { await load() }   // и при возврате с экрана бота — там могли нажать «Закрыть»
            // новая позиция после события бота — подписаться на её цену
            .onChange(of: openSymbols) { _, symbols in live.watch(symbols) }
            .loadState(isLoading: bots == nil && store.botsError == nil,
                       error: bots == nil ? store.botsError : nil) { await load() }
            .overlay {
                if let bots, filtered(bots.filter { tab.matches($0) }).isEmpty {
                    ContentUnavailableView(bots.isEmpty ? "Ботов нет" : "Ничего не найдено",
                                           systemImage: "line.3.horizontal.decrease.circle",
                                           description: Text(bots.isEmpty ? "Создай первого кнопкой «+»."
                                                                          : "Попробуй снять фильтры."))
                }
            }
            .animation(.default, value: tab)
            .animation(.default, value: status)
            .animation(.default, value: side)
            .animation(.default, value: sort)
        }
    }

    private func toggle(_ group: String) {
        var set = collapsed
        if set.contains(group) { set.remove(group) } else { set.insert(group) }
        withAnimation { collapsedRaw = set.sorted().joined(separator: "\n") }
    }

    private func setAll(collapsed: Bool) {
        let names = BotGroup.make(from: (bots ?? []).filter { tab.matches($0) }).map(\.name)
        withAnimation { collapsedRaw = collapsed ? names.joined(separator: "\n") : "" }
    }

    private var isFiltered: Bool { status != .all || side != .all }

    private var filterMenu: some ToolbarContent {
        ToolbarItem(placement: .topBarTrailing) {
            Menu {
                Picker("Статус", selection: $status) {
                    ForEach(StatusFilter.allCases) { Text($0.title).tag($0) }
                }
                Picker("Направление", selection: $side) {
                    ForEach(SideFilter.allCases) { Text($0.title).tag($0) }
                }
                Picker("Сортировка", selection: $sort) {
                    ForEach(BotSortOrder.allCases) { Label($0.title, systemImage: $0.icon).tag($0) }
                }
                Section {
                    Button("Свернуть все группы", systemImage: "rectangle.compress.vertical") { setAll(collapsed: true) }
                    Button("Развернуть все", systemImage: "rectangle.expand.vertical") { setAll(collapsed: false) }
                }
                if isFiltered {
                    Button("Сбросить фильтры", systemImage: "xmark.circle", role: .destructive) {
                        status = .all
                        side = .all
                    }
                }
            } label: {
                Image(systemName: isFiltered ? "line.3.horizontal.decrease.circle.fill"
                                             : "line.3.horizontal.decrease.circle")
            }
        }
    }

    private func filtered(_ bots: [Bot]) -> [Bot] {
        let query = search.trimmingCharacters(in: .whitespaces).lowercased()
        return bots
            .filter(status.matches)
            .filter(side.matches)
            .filter { query.isEmpty || $0.symbol.lowercased().contains(query) || $0.name.lowercased().contains(query) }
            .sorted(by: sort.areInOrder)
    }

    private var openSymbols: [String] { (bots ?? []).filter { $0.open_position != nil }.map(\.symbol) }

    private func load() async {
        await store.loadBots()
        live.watch(openSymbols)   // живые цены — для открытых позиций
    }
}
