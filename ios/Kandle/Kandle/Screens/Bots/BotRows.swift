import SwiftUI

// Строки списка ботов: итог вкладки, заголовок группы, бот.

/// Заголовок группы: стрелка, имя, сколько ботов, в позиции, открытый и закрытый PnL.
struct GroupHeader: View {
    let group: BotGroup
    let isOpen: Bool
    let openPnl: Double

    var body: some View {
        let realized = group.bots.reduce(0) { $0 + $1.total_pnl }
        let inPosition = group.bots.filter { $0.open_position != nil }.count
        HStack(spacing: 6) {
            Image(systemName: "chevron.right")
                .font(.caption2.weight(.bold))
                .foregroundStyle(.tertiary)
                .rotationEffect(.degrees(isOpen ? 90 : 0))
            Text(group.name)
                .lineLimit(1)
                .truncationMode(.middle)
            Text("\(group.bots.count)")
                .foregroundStyle(.tertiary)
            if inPosition > 0 {
                Text("● \(inPosition)")
                    .foregroundStyle(.profit)
            }
            Spacer(minLength: 8)
            if inPosition > 0 {
                Text(openPnl.signedUsdt)
                    .foregroundStyle(openPnl.pnlColor.opacity(0.8))
                    .monospacedDigit()
            }
            Text(realized.signedUsdt)
                .foregroundStyle(realized.pnlColor)
                .monospacedDigit()
        }
        .font(.footnote.weight(.semibold))
        .textCase(nil)
        .contentShape(.rect)   // нажимается вся строка заголовка, а не только текст
    }
}

// MARK: - Итог и строки

/// Итог по ботам выбранной вкладки. На «Все» — с разбивкой реальные / бумага.
struct TotalsCard: View {
    let bots: [Bot]
    let tab: ExchangeTab
    let live: LiveUpdates

    var body: some View {
        let total = bots.reduce(0) { $0 + $1.total_pnl }
        let open = bots.compactMap(live.unrealizedPnl).reduce(0, +)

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

struct BotRow: View {
    let bot: Bot
    /// nil — показываем только монету (имя стратегии уже в заголовке группы)
    let title: String?
    let showExchange: Bool
    let openPnl: Double?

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
                if let openPnl {
                    Text(openPnl.signedUsdt)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(openPnl.pnlColor)
                        .contentTransition(.numericText(value: openPnl))
                        .animation(.default, value: openPnl)
                }
                Text(bot.total_pnl.signedUsdt)
                    .font(.caption)
                    .foregroundStyle(bot.open_position == nil ? bot.total_pnl.pnlColor : .secondary)
            }
            .monospacedDigit()
        }
    }

    private var statusColor: Color {
        if bot.open_position != nil { return .profit }
        return bot.is_active ? .accentColor : .inactive
    }
}
