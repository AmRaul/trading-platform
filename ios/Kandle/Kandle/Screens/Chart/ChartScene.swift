import SwiftUI

/// Данные для панели под графиком, собранные один раз при загрузке:
/// события по свечам (для удержания пальца), уровни позиции и легенда.
/// Сам график рисует страница chart.html — здесь только то, что показывает SwiftUI.
struct ChartScene {
    struct Level {
        let price: Double
        let title: String
        let color: Color
    }

    struct Event {
        let text: String
        let color: Color
    }

    struct LegendItem {
        let title: String
        let color: Color
    }

    private(set) var events: [Int: [Event]] = [:]          // начало свечи → что на ней произошло
    private(set) var levels: [Level] = []
    private(set) var legend: [LegendItem] = []
    private var botOrder: [Int] = []

    static let empty = ChartScene()
    private init() {}

    /// Цвет бота — по его порядку в ответе, как у значков на графике.
    func botColor(_ id: Int) -> Color { ChartPalette.bot(botOrder.firstIndex(of: id) ?? 0) }

    init(_ chart: BotsChart) {
        botOrder = chart.bots.map(\.id)
        let clock = Date.FormatStyle.dateTime.hour().minute()
        func time(_ t: Int) -> String { Date(timeIntervalSince1970: TimeInterval(t)).formatted(clock) }
        func name(_ id: Int) -> String { chart.bots.first { $0.id == id }?.name ?? "бот \(id)" }
        func add(_ t: Int, _ text: String, _ color: Color) {
            events[chart.barTime(t), default: []].append(Event(text: text, color: color))
        }
        let signalColor = ChartPalette.color(ChartPalette.signal)

        // Индикаторы в легенду и сигналы в события; одинаковые у нескольких ботов — один раз
        var legendSeen = Set<String>()
        var signalSeen = Set<String>()
        for b in chart.bots {
            guard let overlay = b.overlay else { continue }
            for line in overlay.lines where !line.points.isEmpty {
                // Supertrend ↑ и ↓ — одной строкой
                let title = line.id.hasPrefix("st_") ? String(line.name.dropLast(2)) : line.name
                if legendSeen.insert(title).inserted {
                    legend.append(LegendItem(title: title, color: ChartPalette.line(line.id)))
                }
            }
            for s in overlay.signals where signalSeen.insert("\(b.side)-\(s.time)-\(s.kind)").inserted {
                add(s.time, "Сигнал \(s.kind == "entry" ? "входа" : "выхода") \(b.side): \(s.reason)", signalColor)
            }
        }

        // Что боты сделали на самом деле
        for o in chart.orders {
            add(o.time, "\(time(o.time)) \(name(o.bot_id)): ордер #\(o.order_number) \(o.side) по \(o.price.price)",
                botColor(o.bot_id))
        }
        for x in chart.exits {
            let pnl = String(format: "%+.1f$", x.pnl)
            let percent = String(format: "%+.2f%%", x.pnl_percent)
            add(x.time, "\(time(x.time)) \(name(x.bot_id)): выход (\(Labels.exitReason(x.reason))) по \(x.price.price), \(pnl) (\(percent)), ордеров \(x.total_orders)",
                ChartPalette.color(x.pnl >= 0 ? ChartPalette.profit : ChartPalette.loss))
        }

        // Уровни открытых позиций — списком под графиком (на графике они у шкалы цен)
        let several = chart.open_positions.count > 1
        for p in chart.open_positions {
            let who = several ? name(p.bot_id) + " · " : ""
            func level(_ price: Double?, _ title: String, _ color: Color) {
                if let price { levels.append(Level(price: price, title: who + title, color: color)) }
            }
            level(p.average_price, "средняя", botColor(p.bot_id))
            level(p.current_sl, "стоп", ChartPalette.color(ChartPalette.loss))
            level(p.take_profit, "тейк", ChartPalette.color(ChartPalette.profit))
            level(p.trailing_from, "трейлинг отсюда", ChartPalette.color(ChartPalette.trailing))
            for o in p.planned_orders ?? [] {
                level(o.price, "ордер #\(o.number) · \(o.size_usdt.usdt)", botColor(p.bot_id))
            }
        }
    }
}
