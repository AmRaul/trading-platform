import SwiftUI

/// Скринер, как на сайте: волатильные монеты из топ-50 Bybit по обороту.
/// Сверху — монеты с режимом (памп, слив, разворот), дальше — по силе движения за сутки.
/// Тап — монета уходит в терминал.
struct ScreenerView: View {
    let onSelect: (String) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var reply: ScreenerReply?
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                if let reply {
                    if let error = reply.error {
                        Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.warning)
                    }
                    Section {
                        ForEach(sorted(reply.rows)) { row in
                            Button {
                                onSelect(row.symbol)
                                dismiss()
                            } label: {
                                ScreenerRow(row: row)
                            }
                            .buttonStyle(.plain)
                        }
                    } footer: {
                        Text("Свеча — средняя минутная свеча, %. Час — доля оборота последнего часа в дневном. Диапазон — где цена между лоем (0%) и хаем (100%) дня.")
                    }
                }
            }
            .listStyle(.plain)
            .navigationTitle("Скринер")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Закрыть") { dismiss() } }
            }
            .refreshable { await load() }
            .task { await load() }
            .loadState(isLoading: reply == nil && error == nil, error: reply == nil ? error : nil) { await load() }
        }
    }

    private func load() async {
        do {
            reply = try await APIClient.shared.get("/api/terminal/screener")
            error = nil
        } catch {
            self.error = DataStore.message(error)
        }
    }

    private func sorted(_ rows: [ScreenerReply.Row]) -> [ScreenerReply.Row] {
        rows.sorted {
            let a = ScreenerReply.regimeTitle($0.regime) != nil && $0.regime != "COOLING"
            let b = ScreenerReply.regimeTitle($1.regime) != nil && $1.regime != "COOLING"
            if a != b { return a }
            return abs($0.change_24h_pct ?? 0) > abs($1.change_24h_pct ?? 0)
        }
    }
}

private struct ScreenerRow: View {
    let row: ScreenerReply.Row

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text(row.symbol).font(.subheadline.weight(.semibold))
                if let title = ScreenerReply.regimeTitle(row.regime) {
                    Text(title)
                        .font(.caption2.weight(.bold))
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .foregroundStyle(color)
                        .background(color.opacity(0.15), in: .capsule)
                }
                Spacer()
                if let change = row.change_24h_pct {
                    Text(change.formatted(.number.precision(.fractionLength(2)).sign(strategy: .always())) + " %")
                        .font(.subheadline.weight(.semibold))
                        .monospacedDigit()
                        .foregroundStyle(change.pnlColor)
                }
            }
            HStack(spacing: 12) {
                stat("Свеча", row.avg_candle_pct)
                stat("Час", row.vol_1h_pct)
                stat("Диапазон", row.range_pct)
                Spacer()
                if let price = row.last_price {
                    Text(price.price).font(.caption).monospacedDigit().foregroundStyle(.secondary)
                }
            }
            if let hint = ScreenerReply.regimeHint(row.regime), row.regime != "COOLING" {
                Text(hint).font(.caption2).foregroundStyle(.secondary)
            }
        }
        .contentShape(.rect)
    }

    private var color: Color {
        switch row.regime {
        case "PUMPING": .profit
        case "DUMPING": .loss
        case "TURNING": .warning
        default: .inactive
        }
    }

    private func stat(_ title: String, _ value: Double?) -> some View {
        Text("\(title) \(value.map { $0.formatted(.number.precision(.fractionLength(0...2))) } ?? "—")%")
            .font(.caption)
            .foregroundStyle(.secondary)
            .monospacedDigit()
    }
}
