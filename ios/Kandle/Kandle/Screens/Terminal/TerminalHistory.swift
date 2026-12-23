import SwiftUI

/// Закрытые сделки счёта с биржи: и ручные, и ботов — как в истории приложения биржи.
/// Грузится при открытии раздела и по «потянуть вниз», без опроса.
struct HistoryList: View {
    let accountKey: String?
    /// Тап по сделке — монета в терминал (график, форма)
    let onSelect: (String) -> Void

    @Environment(TerminalStore.self) private var terminal
    @State private var days = 7
    @State private var history: TerminalHistory?
    @State private var error: String?

    var body: some View {
        VStack(spacing: 10) {
            Picker("Период", selection: $days) {
                Text("7 дней").tag(7)
                Text("30 дней").tag(30)
                Text("90 дней").tag(90)
            }
            .pickerStyle(.segmented)

            if let history {
                summary(history)
                if history.closed.isEmpty {
                    hint("Закрытых сделок за \(days) дн. нет", icon: "clock")
                }
                ForEach(history.closed.sorted { $0.closed_at_ms > $1.closed_at_ms }) { trade in
                    Button { onSelect(trade.symbol) } label: { row(trade) }
                        .buttonStyle(.plain)
                }
            } else if let error {
                hint(error, icon: "exclamationmark.triangle")
            } else {
                ProgressView().padding(.top, 30)
            }
        }
        .task(id: "\(accountKey ?? "")|\(days)") { await load() }
    }

    private func load() async {
        do {
            let new = try await terminal.history(days: days)
            history = new
            error = nil
        } catch is CancellationError {
        } catch {
            if (error as? URLError)?.code == .cancelled { return }
            history = nil
            self.error = DataStore.message(error)
        }
    }

    private func summary(_ h: TerminalHistory) -> some View {
        MetricsGrid {
            Metric(title: "Итог", value: h.total_pnl.signedUsdt, color: h.total_pnl.pnlColor)
            Metric(title: "Сделок", value: "\(h.count)")
            Metric(title: "В плюс", value: h.count > 0 ? "\(h.wins) · \(h.wins * 100 / h.count)%" : "—")
        }
        .card()
    }

    private func row(_ t: TerminalHistory.ClosedTrade) -> some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(t.symbol).font(.subheadline.weight(.semibold))
                    SideBadge(side: t.side)
                }
                Text("\(t.entry_price.price) → \(t.exit_price.price) · \(t.value_usdt.usdt)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 4) {
                Text(t.pnl.signedUsdt)
                    .font(.subheadline.weight(.semibold))
                    .monospacedDigit()
                    .foregroundStyle(t.pnl.pnlColor)
                Text(t.closedAt.formatted(.dateTime.day().month().hour().minute()))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .contentShape(.rect)
        .card()
    }
}

/// Журнал терминала: каждое действие из приложения и с сайта — что просили и чем кончилось.
struct JournalList: View {
    let accountKey: String?
    let onSelect: (String) -> Void

    @Environment(TerminalStore.self) private var terminal
    @State private var entries: [JournalEntry]?
    @State private var error: String?

    var body: some View {
        VStack(spacing: 10) {
            if let entries {
                if entries.isEmpty { hint("Действий в терминале ещё не было", icon: "list.bullet.rectangle") }
                ForEach(entries) { e in
                    Button { if let s = e.symbol { onSelect(s) } } label: { row(e) }
                        .buttonStyle(.plain)
                        .disabled(e.symbol == nil)
                }
            } else if let error {
                hint(error, icon: "exclamationmark.triangle")
            } else {
                ProgressView().padding(.top, 30)
            }
        }
        .task(id: accountKey) {
            do {
                entries = try await terminal.journal()
                error = nil
            } catch {
                self.error = DataStore.message(error)
            }
        }
    }

    private func row(_ e: JournalEntry) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: e.success ? "checkmark.circle.fill" : "xmark.octagon.fill")
                .foregroundStyle(e.success ? Color.profit : Color.danger)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(e.symbol ?? "—").font(.subheadline.weight(.semibold))
                    if let side = e.side { SideBadge(side: side) }
                    Spacer()
                    if let date = e.date {
                        Text(date.formatted(.dateTime.day().month().hour().minute()))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                Text(e.title).font(.caption)
                if let details = details(e) {
                    Text(details).font(.caption).foregroundStyle(.secondary).monospacedDigit()
                }
                if let error = e.error {
                    Text(error).font(.caption).foregroundStyle(.danger)
                }
            }
        }
        .contentShape(.rect)
        .card()
    }

    private func details(_ e: JournalEntry) -> String? {
        var parts: [String] = []
        if let p = e.price, p > 0 { parts.append("цена \(p.price)") }
        if let sl = e.stop_loss { parts.append(sl == 0 ? "стоп снят" : "стоп \(sl.price)") }
        if let tp = e.take_profit { parts.append(tp == 0 ? "тейк снят" : "тейк \(tp.price)") }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }
}

private func hint(_ text: String, icon: String) -> some View {
    Label(text, systemImage: icon)
        .font(.subheadline)
        .foregroundStyle(.secondary)
        .frame(maxWidth: .infinity)
        .padding(.vertical, 32)
}
