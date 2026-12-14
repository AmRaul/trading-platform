import SwiftUI

// Вкладки бирж, группы по стратегии и фильтры списка ботов.

// MARK: - Вкладки и группы

enum ExchangeTab: String, CaseIterable, Identifiable {
    case all, cryptorg, bybit, bitget, paper   // порядок вкладок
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

// MARK: - Фильтры меню

enum StatusFilter: String, CaseIterable, Identifiable {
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

enum SideFilter: String, CaseIterable, Identifiable {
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

enum BotSortOrder: String, CaseIterable, Identifiable {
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
