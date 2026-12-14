import SwiftUI

/// Стакан, как в приложении биржи: продажи сверху, последняя цена посередине, покупки снизу.
/// Полоска за строкой — накопленный объём от середины. Тап по цене — подставить её в лимитный ордер.
struct OrderBookView: View {
    let feed: MarketFeed
    /// nil — лимит на этой бирже недоступен (Cryptorg): тап ничего не делает.
    let onPick: ((Double) -> Void)?

    var rows = 7
    @State private var stepIndex: Int?   // nil — без группировки

    private var steps: [Double] { BookGrouping.steps(for: feed.last ?? feed.bids.first?.price ?? 0) }
    private var step: Double? { stepIndex.flatMap { steps.indices.contains($0) ? steps[$0] : nil } }

    var body: some View {
        let asks = Array(BookGrouping.group(feed.asks, step: step, isBid: false).prefix(rows))
        let bids = Array(BookGrouping.group(feed.bids, step: step, isBid: true).prefix(rows))
        let askDepth = cumulative(asks)
        let bidDepth = cumulative(bids)
        let maxDepth = max(askDepth.last ?? 0, bidDepth.last ?? 0, .leastNonzeroMagnitude)
        // с группировкой — знаков как у шага; без неё — сколько есть в самих ценах (BTC 46948.3 → 1)
        let decimals = step.map { Self.decimals($0) } ?? Self.observedDecimals(Array(feed.bids.prefix(rows)) + Array(feed.asks.prefix(rows)))

        VStack(spacing: 1) {
            header
            ForEach(Array(asks.enumerated().reversed()), id: \.offset) { i, level in
                row(level, depth: askDepth[i] / maxDepth, color: .loss, decimals: decimals)
            }
            mid(decimals: decimals)
            ForEach(Array(bids.enumerated()), id: \.offset) { i, level in
                row(level, depth: bidDepth[i] / maxDepth, color: .profit, decimals: decimals)
            }
            if feed.bids.isEmpty && feed.asks.isEmpty {
                ProgressView().frame(maxWidth: .infinity, minHeight: 120)
            }
        }
        .font(.caption2)
        .monospacedDigit()
    }

    private var header: some View {
        HStack {
            Text("Цена")
            Spacer()
            Menu {
                Picker("Шаг", selection: $stepIndex) {
                    Text("Без группировки").tag(Int?.none)
                    ForEach(steps.indices, id: \.self) { i in
                        Text(steps[i].plain).tag(Int?.some(i))
                    }
                }
            } label: {
                HStack(spacing: 2) {
                    Text(step?.plain ?? "Объём")
                    Image(systemName: "chevron.down").imageScale(.small)
                }
            }
        }
        .foregroundStyle(.secondary)
        .padding(.bottom, 4)
    }

    private func row(_ level: MarketFeed.Level, depth: Double, color: Color, decimals: Int) -> some View {
        Button { onPick?(level.price) } label: {
            HStack {
                Text(level.price.formatted(.number.precision(.fractionLength(decimals)).grouping(.never)))
                    .foregroundStyle(color)
                Spacer(minLength: 4)
                Text(Self.compact(level.size)).foregroundStyle(.primary)
            }
            .lineLimit(1)
            .padding(.horizontal, 4)
            .frame(height: 18)
            .background(alignment: .trailing) {
                color.opacity(0.15)
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .scaleEffect(x: depth, anchor: .trailing)
            }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
    }

    private func mid(decimals: Int) -> some View {
        Button { if let last = feed.last { onPick?(last) } } label: {
            HStack(spacing: 2) {
                Text(feed.last.map { $0.formatted(.number.precision(.fractionLength(decimals)).grouping(.never)) } ?? "—")
                    .font(.subheadline.weight(.bold))
                    .contentTransition(.numericText())
                if feed.direction != 0 {
                    Image(systemName: feed.direction > 0 ? "arrow.up" : "arrow.down").imageScale(.small)
                }
                Spacer()
                if !feed.isLive {
                    Image(systemName: "wifi.slash").foregroundStyle(.secondary)
                }
            }
            .foregroundStyle(feed.direction > 0 ? .profit : feed.direction < 0 ? .loss : .primary)
            .padding(.horizontal, 4)
            .padding(.vertical, 5)
        }
        .buttonStyle(.plain)
    }

    private func cumulative(_ levels: [MarketFeed.Level]) -> [Double] {
        var total = 0.0
        return levels.map { total += $0.size; return total }
    }

    /// Знаков после запятой под шаг: 0.01 → 2, 1 → 0.
    static func decimals(_ step: Double) -> Int {
        guard step > 0 else { return 2 }
        return max(0, Int(-floor(log10(step) + 1e-9)))
    }

    /// Знаков после запятой в ценах уровней: шаг цены биржи виден по самим ценам.
    static func observedDecimals(_ levels: [MarketFeed.Level]) -> Int {
        let counts = levels.map { level -> Int in
            let text = String(level.price)          // "46948.3", "0.0001234", "100.0"
            guard let dot = text.firstIndex(of: "."), !text.contains("e") else { return 0 }
            let fraction = text[text.index(after: dot)...]
            return fraction == "0" ? 0 : fraction.count
        }
        return min(counts.max() ?? 2, 8)
    }

    /// 1 234 567 → 1.2M, 12 345 → 12.3K, 0.0123 → 0.0123
    static func compact(_ v: Double) -> String {
        switch v {
        case 1_000_000...: return (v / 1_000_000).formatted(.number.precision(.fractionLength(1))) + "M"
        case 10_000...: return (v / 1000).formatted(.number.precision(.fractionLength(1))) + "K"
        default: return v.formatted(.number.precision(.significantDigits(1...4)).grouping(.never))
        }
    }
}
