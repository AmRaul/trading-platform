import SwiftUI

struct TradesView: View {
    @Environment(LiveUpdates.self) private var live
    @State private var trades: [Trade]?
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                if let trades {
                    // группируем по дням закрытия: «Сегодня», «Вчера», «12 дек.»
                    ForEach(groupedByDay(trades), id: \.day) { group in
                        Section {
                            ForEach(group.trades) { TradeRow(trade: $0, showSymbol: true) }
                        } header: {
                            HStack {
                                Text(dayTitle(group.day))
                                Spacer()
                                let sum = group.trades.reduce(0) { $0 + $1.pnl }
                                Text(sum.signedUsdt)
                                    .foregroundStyle(sum.pnlColor)
                                    .monospacedDigit()
                            }
                        }
                    }
                }
            }
            .listSectionSpacing(.compact)
            .navigationTitle("Сделки")
            .refreshable { await load() }
            .onChange(of: live.botsVersion) { Task { await load() } }   // закрылась позиция — новая сделка
            .task { if trades == nil { await load() } }
            .loadState(isLoading: trades == nil && error == nil,
                       error: trades == nil ? error : nil) { await load() }
            .overlay {
                if trades?.isEmpty == true {
                    ContentUnavailableView("Сделок нет", systemImage: "list.bullet.rectangle")
                }
            }
        }
    }

    private func load() async {
        do {
            trades = try await APIClient.shared.get("/api/trades/")
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func groupedByDay(_ trades: [Trade]) -> [(day: Date, trades: [Trade])] {
        let calendar = Calendar.current
        let groups = Dictionary(grouping: trades) { calendar.startOfDay(for: $0.closed_at) }
        return groups.keys.sorted(by: >).map { (day: $0, trades: groups[$0]!) }
    }

    private func dayTitle(_ day: Date) -> String {
        let calendar = Calendar.current
        if calendar.isDateInToday(day) { return "Сегодня" }
        if calendar.isDateInYesterday(day) { return "Вчера" }
        return day.formatted(.dateTime.day().month(.abbreviated).year())
    }
}

/// Строка сделки — общая для вкладки «Сделки» и экрана бота.
struct TradeRow: View {
    let trade: Trade
    let showSymbol: Bool
    var showDate = false     // на экране бота сделки не сгруппированы по дням — показываем дату

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    if showSymbol {
                        Text(trade.symbol)
                            .font(.headline)
                    }
                    SideBadge(side: trade.side)
                    Text(Labels.exitReason(trade.exit_reason))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Text("\(trade.average_price.price) → \(trade.exit_price.price)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 4) {
                Text(trade.pnl.signedUsdt)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(trade.pnl.pnlColor)
                    .monospacedDigit()
                Text(trade.closed_at.formatted(date: showDate ? .numeric : .omitted, time: .shortened))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
    }
}
