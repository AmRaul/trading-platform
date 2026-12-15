import SwiftUI

/// Выбор монеты из списка USDT-перпов биржи: поиск, цена, изменение за сутки, оборот.
/// Монету не вводят руками — значит, нельзя создать бота на несуществующую пару с опечаткой.
struct SymbolPicker: View {
    @Binding var symbol: String
    /// Монеты, на которых у этой стратегии уже есть бот, — помечаем, чтобы не сделать дубль.
    let taken: Set<String>
    /// Чей список: bybit (боты, Cryptorg) или bitget.
    var exchange = "bybit"

    @Environment(\.dismiss) private var dismiss
    @State private var symbols: [MarketSymbol]?
    @State private var error: String?
    @State private var search = ""

    var body: some View {
        List(shown) { s in
            Button {
                symbol = s.symbol
                dismiss()
            } label: {
                SymbolRow(item: s, isTaken: taken.contains(s.symbol), isSelected: s.symbol == symbol)
            }
            .buttonStyle(.plain)
        }
        .listStyle(.plain)
        .navigationTitle("Монета")
        .navigationBarTitleDisplayMode(.inline)
        .searchable(text: $search, placement: .navigationBarDrawer(displayMode: .always), prompt: "BTC, SOL, PEPE…")
        .autocorrectionDisabled()
        .textInputAutocapitalization(.characters)
        .task { if symbols == nil { await load() } }
        .loadState(isLoading: symbols == nil && error == nil, error: symbols == nil ? error : nil) { await load() }
        .overlay {
            if symbols != nil && shown.isEmpty {
                ContentUnavailableView.search(text: search)
            }
        }
    }

    /// По обороту — сверху самые ликвидные; поиск по названию монеты.
    private var shown: [MarketSymbol] {
        let q = search.trimmingCharacters(in: .whitespaces).uppercased()
        let list = (symbols ?? []).sorted { ($0.turnover_24h ?? 0) > ($1.turnover_24h ?? 0) }
        guard !q.isEmpty else { return list }
        // точное совпадение монеты — первым
        return list.filter { $0.symbol.contains(q) }
            .sorted { ($0.base == q ? 0 : 1) < ($1.base == q ? 0 : 1) }
    }

    private func load() async {
        do {
            symbols = try await (exchange == "bitget" ? SymbolCache.bitget() : SymbolCache.bybit())
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}

/// Список монет меняется редко — держим в памяти, пока приложение открыто (сервер тоже кэширует).
enum SymbolCache {
    private static var cached: [String: (at: Date, list: [MarketSymbol])] = [:]

    /// Цены и сигналы всех ботов — с Bybit, поэтому монета должна быть на Bybit.
    static func bybit() async throws -> [MarketSymbol] { try await load("bybit") }
    static func bitget() async throws -> [MarketSymbol] { try await load("bitget") }

    private static func load(_ exchange: String) async throws -> [MarketSymbol] {
        if let hit = cached[exchange], Date.now.timeIntervalSince(hit.at) < 300 { return hit.list }
        // ответ: {exchange, symbols: [...], stale} — список внутри объекта
        let reply: SymbolsReply = try await APIClient.shared.get("/api/terminal/symbols?exchange=\(exchange)")
        if reply.symbols.isEmpty { throw APIError(message: reply.error ?? "Биржа не отдала список монет") }
        cached[exchange] = (.now, reply.symbols)
        return reply.symbols
    }
}

private struct SymbolsReply: Decodable {
    let symbols: [MarketSymbol]
    let error: String?
}

private struct SymbolRow: View {
    let item: MarketSymbol
    let isTaken: Bool
    let isSelected: Bool

    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(item.base).font(.subheadline.weight(.semibold))
                    if isTaken {
                        Text("уже есть")
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 5).padding(.vertical, 1)
                            .foregroundStyle(.warning)
                            .background(Color.warning.opacity(0.15), in: .capsule)
                    }
                }
                if let t = item.turnover_24h {
                    Text("оборот \(t.formatted(.number.notation(.compactName).precision(.significantDigits(3)))) $")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 2) {
                if let p = item.last_price {
                    Text(p.price).font(.subheadline).monospacedDigit()
                }
                if let ch = item.change_24h_pct {
                    Text(String(format: "%+.2f%%", ch))
                        .font(.caption)
                        .monospacedDigit()
                        .foregroundStyle(ch >= 0 ? .profit : .loss)
                }
            }
            if isSelected {
                Image(systemName: "checkmark").foregroundStyle(.tint).font(.subheadline.weight(.semibold))
            }
        }
        .contentShape(.rect)
    }
}
