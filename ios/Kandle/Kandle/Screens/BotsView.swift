import SwiftUI

/// Список ботов как на сайте: вкладки по биржам, внутри — группы по стратегии.
struct BotsView: View {
    @State private var bots: [Bot]?
    @State private var error: String?

    @AppStorage("botsExchangeTab") private var tab: ExchangeTab = .all   // запоминается между запусками
    @State private var search = ""
    @State private var status: StatusFilter = .all
    @State private var side: SideFilter = .all
    @State private var sort: SortOrder = .openPnl

    var body: some View {
        NavigationStack {
            List {
                if let bots {
                    let inTab = bots.filter { tab.matches($0) }
                    let shown = filtered(inTab)

                    Section {
                        VStack(spacing: 12) {
                            if availableTabs(bots).count > 2 {
                                Picker("Биржа", selection: $tab) {
                                    ForEach(availableTabs(bots)) { Text($0.title).tag($0) }
                                }
                                .pickerStyle(.segmented)
                            }
                            if search.isEmpty { TotalsCard(bots: inTab, tab: tab) }
                        }
                    }
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets())

                    ForEach(BotGroup.make(from: shown)) { group in
                        Section {
                            ForEach(group.bots) { bot in
                                NavigationLink(value: bot.id) {
                                    BotRow(bot: bot, title: group.title(for: bot), showExchange: tab == .all)
                                }
                            }
                        } header: {
                            GroupHeader(group: group)
                        }
                    }
                }
            }
            .listSectionSpacing(.compact)
            .navigationTitle("Боты")
            .searchable(text: $search, prompt: "Монета или стратегия")
            .toolbar { filterMenu }
            .navigationDestination(for: Int.self) { id in
                if let bot = bots?.first(where: { $0.id == id }) {
                    BotDetailView(bot: bot)
                }
            }
            .refreshable { await load() }
            .task { await load() }   // и при возврате с экрана бота — там могли нажать «Закрыть»
            .loadState(isLoading: bots == nil && error == nil,
                       error: bots == nil ? error : nil) { await load() }
            .overlay {
                if let bots, filtered(bots.filter { tab.matches($0) }).isEmpty {
                    ContentUnavailableView(bots.isEmpty ? "Ботов нет" : "Ничего не найдено",
                                           systemImage: "line.3.horizontal.decrease.circle",
                                           description: Text(bots.isEmpty ? "Создать бота можно на сайте."
                                                                          : "Попробуй снять фильтры."))
                }
            }
            .animation(.default, value: tab)
            .animation(.default, value: status)
            .animation(.default, value: side)
            .animation(.default, value: sort)
        }
    }

    /// «Все» + только те биржи, где есть боты
    private func availableTabs(_ bots: [Bot]) -> [ExchangeTab] {
        ExchangeTab.allCases.filter { $0 == .all || bots.contains(where: $0.matches) }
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
                    ForEach(SortOrder.allCases) { Label($0.title, systemImage: $0.icon).tag($0) }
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

    private func load() async {
        do {
            bots = try await APIClient.shared.get("/api/bots/")   // слеш в конце обязателен, см. APIClient.send
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}

// MARK: - Вкладки и группы

enum ExchangeTab: String, CaseIterable, Identifiable {
    case all, paper, bybit, bitget, cryptorg
    var id: Self { self }

    var title: String {
        switch self {
        case .all: "Все"
        case .paper: "Бумага"
        case .bybit: "Bybit"
        case .bitget: "Bitget"
        case .cryptorg: "Cryptorg"
        }
    }

    func matches(_ bot: Bot) -> Bool {
        self == .all || bot.exchange == rawValue
    }
}

/// Боты одной стратегии вместе: «Шорт альтов · … · SOLUSDT» → группа «Шорт альтов · …».
/// Одиночные боты (без « · » в имени и без пары) — в «Отдельные боты», в конце. Как на сайте.
struct BotGroup: Identifiable {
    static let other = "Отдельные боты"
    let name: String
    let bots: [Bot]
    var id: String { name }

    static func strategy(of bot: Bot) -> String {
        let suffix = " · \(bot.symbol)"
        return bot.name.hasSuffix(suffix) ? String(bot.name.dropLast(suffix.count)) : bot.name
    }

    static func make(from bots: [Bot]) -> [BotGroup] {
        var order: [String] = []
        var byName: [String: [Bot]] = [:]
        for bot in bots {
            var key = strategy(of: bot)
            if !key.contains(" · ") && bots.filter({ strategy(of: $0) == key }).count < 2 { key = other }
            if byName[key] == nil { order.append(key) }
            byName[key, default: []].append(bot)
        }
        let groups = order.map { BotGroup(name: $0, bots: byName[$0]!) }
        return groups.filter { $0.name != other } + groups.filter { $0.name == other }
    }

    /// Внутри группы длинное имя стратегии не повторяем — только монета
    func title(for bot: Bot) -> String? {
        name == BotGroup.other ? bot.name : nil
    }
}

private struct GroupHeader: View {
    let group: BotGroup

    var body: some View {
        let realized = group.bots.reduce(0) { $0 + $1.total_pnl }
        let inPosition = group.bots.filter { $0.open_position != nil }.count
        HStack(spacing: 6) {
            Text(group.name)
                .lineLimit(1)
                .truncationMode(.middle)
            Text("\(group.bots.count)")
                .foregroundStyle(.tertiary)
            if inPosition > 0 {
                Text("● \(inPosition)")
                    .foregroundStyle(.green)
            }
            Spacer(minLength: 8)
            Text(realized.signedUsdt)
                .foregroundStyle(realized.pnlColor)
                .monospacedDigit()
        }
        .font(.footnote.weight(.semibold))
        .textCase(nil)
    }
}

// MARK: - Фильтры меню

private enum StatusFilter: String, CaseIterable, Identifiable {
    case all, inPosition, waiting, stopped
    var id: Self { self }

    var title: String {
        switch self {
        case .all: "Любой статус"
        case .inPosition: "В позиции"
        case .waiting: "Ждут входа"
        case .stopped: "Остановлены"
        }
    }

    func matches(_ bot: Bot) -> Bool {
        switch self {
        case .all: true
        case .inPosition: bot.open_position != nil
        case .waiting: bot.is_active && bot.open_position == nil
        case .stopped: !bot.is_active && bot.open_position == nil
        }
    }
}

private enum SideFilter: String, CaseIterable, Identifiable {
    case all, long, short
    var id: Self { self }

    var title: String {
        switch self {
        case .all: "LONG и SHORT"
        case .long: "Только LONG"
        case .short: "Только SHORT"
        }
    }

    func matches(_ bot: Bot) -> Bool {
        switch self {
        case .all: true
        case .long: bot.side == "LONG"
        case .short: bot.side == "SHORT"
        }
    }
}

private enum SortOrder: String, CaseIterable, Identifiable {
    case openPnl, totalPnl, symbol, newest
    var id: Self { self }

    var title: String {
        switch self {
        case .openPnl: "Сначала в позиции"
        case .totalPnl: "По итогу PnL"
        case .symbol: "По монете"
        case .newest: "Сначала новые"
        }
    }

    var icon: String {
        switch self {
        case .openPnl: "chart.line.uptrend.xyaxis"
        case .totalPnl: "dollarsign.circle"
        case .symbol: "textformat"
        case .newest: "clock"
        }
    }

    func areInOrder(_ a: Bot, _ b: Bot) -> Bool {
        switch self {
        case .openPnl:
            let rank = { (bot: Bot) in bot.open_position != nil ? 0 : bot.is_active ? 1 : 2 }
            if rank(a) != rank(b) { return rank(a) < rank(b) }
            return abs(a.open_position?.unrealized_pnl ?? 0) > abs(b.open_position?.unrealized_pnl ?? 0)
        case .totalPnl: return a.total_pnl > b.total_pnl
        case .symbol: return a.symbol < b.symbol
        case .newest: return a.created_at > b.created_at
        }
    }
}

// MARK: - Итог и строки

/// Итог по ботам выбранной вкладки. На «Все» — с разбивкой реальные / бумага.
private struct TotalsCard: View {
    let bots: [Bot]
    let tab: ExchangeTab

    var body: some View {
        let total = bots.reduce(0) { $0 + $1.total_pnl }
        let open = bots.compactMap(\.open_position).reduce(0) { $0 + $1.unrealized_pnl }

        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(tab == .all ? "PnL всех ботов за всё время" : "PnL · \(tab.title)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                HeroNumber(text: total.signedUsdt, color: total.pnlColor)
            }
            MetricsGrid {
                if tab == .all {
                    let real = bots.filter { !$0.isPaper }.reduce(0) { $0 + $1.total_pnl }
                    let paper = bots.filter(\.isPaper).reduce(0) { $0 + $1.total_pnl }
                    Metric(title: "Реальные", value: real.signedUsdt, color: real.pnlColor)
                    Metric(title: "Бумага", value: paper.signedUsdt, color: paper.pnlColor)
                } else {
                    Metric(title: "Активных", value: "\(bots.filter(\.is_active).count) из \(bots.count)")
                    Metric(title: "В позиции", value: "\(bots.filter { $0.open_position != nil }.count)")
                }
                Metric(title: "Открыто", value: open.signedUsdt, color: open.pnlColor)
            }
        }
        .card()
    }
}

private struct BotRow: View {
    let bot: Bot
    /// nil — показываем только монету (имя стратегии уже в заголовке группы)
    let title: String?
    let showExchange: Bool

    var body: some View {
        HStack(spacing: 10) {
            Circle()
                .fill(statusColor)
                .frame(width: 7, height: 7)

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(bot.symbol)
                        .font(.subheadline.weight(.semibold))
                    SideBadge(side: bot.side)
                    if showExchange { ExchangeBadge(exchange: bot.exchange) }
                }
                Text(title ?? (bot.open_position != nil ? "в позиции"
                               : bot.is_active ? Labels.botState(bot.state) : "остановлен"))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }

            Spacer()

            VStack(alignment: .trailing, spacing: 3) {
                if let position = bot.open_position {
                    Text(position.unrealized_pnl.signedUsdt)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(position.unrealized_pnl.pnlColor)
                }
                Text(bot.total_pnl.signedUsdt)
                    .font(.caption)
                    .foregroundStyle(bot.open_position == nil ? bot.total_pnl.pnlColor : .secondary)
            }
            .monospacedDigit()
        }
    }

    private var statusColor: Color {
        if bot.open_position != nil { return .green }
        return bot.is_active ? .accentColor : .gray
    }
}
