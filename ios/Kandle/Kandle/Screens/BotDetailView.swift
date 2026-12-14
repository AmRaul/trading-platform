import SwiftUI
import Charts

struct BotDetailView: View {
    /// Бот приходит из списка; после действий и при «потяни вниз» перечитываем его с сервера.
    @State var bot: Bot
    @Environment(LiveUpdates.self) private var live

    @State private var trades: [Trade]?
    @State private var error: String?
    @State private var showAllTrades = false

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                HeaderCard(bot: bot, openPnl: live.unrealizedPnl(of: bot))

                NavigationLink {
                    ChartView(bot: bot)
                } label: {
                    HStack {
                        Label("График", systemImage: "chart.xyaxis.line")
                            .font(.subheadline.weight(.semibold))
                        Spacer()
                        Text("свечи, сигналы, ордера")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Image(systemName: "chevron.right")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.tertiary)
                    }
                    .card()
                }
                .buttonStyle(.plain)

                if bot.forward_test == nil {
                    BotControls(bot: bot) { await reload() }
                }

                if let position = bot.open_position {
                    PositionCard(position: position, maxOrders: bot.config?.order_count,
                                 price: live.prices[bot.symbol])
                }

                if let trades, trades.count >= 2 {
                    VStack(alignment: .leading, spacing: 12) {
                        CardTitle("Накопленный PnL")
                        PnlChart(trades: trades)
                            .frame(height: 150)
                    }
                    .card()

                    StatsCard(stats: TradeStats(trades: trades))
                }

                if let config = bot.config {
                    StrategyCard(config: config)
                }

                tradesCard

                Text("ID \(bot.id) · создан \(bot.created_at.formatted(date: .abbreviated, time: .omitted))")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
                    .padding(.top, 4)
            }
            .padding(.horizontal, 16)
            .padding(.bottom, 24)
        }
        .background(Color(.systemGroupedBackground))
        .navigationTitle(bot.symbol)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .topBarTrailing) { LiveBadge() } }
        .refreshable { await reload() }
        .task {
            live.watch([bot.symbol])
            if trades == nil { await loadTrades() }
        }
        .onChange(of: live.botsVersion) { Task { await reload() } }
    }

    private var tradesCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            CardTitle(trades.map { "Сделки · \($0.count)" } ?? "Сделки")
            if let trades {
                if trades.isEmpty {
                    Text("Пока ни одной")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                let shown = showAllTrades ? trades : Array(trades.prefix(5))
                ForEach(shown) { trade in
                    TradeRow(trade: trade, showSymbol: false, showDate: true)
                    if trade.id != shown.last?.id { Divider() }
                }
                if trades.count > 5 {
                    Button(showAllTrades ? "Свернуть" : "Показать все \(trades.count)") {
                        withAnimation { showAllTrades.toggle() }
                    }
                    .font(.subheadline)
                    .padding(.top, 2)
                }
            } else if let error {
                Label(error, systemImage: "exclamationmark.triangle")
                    .font(.subheadline)
                    .foregroundStyle(.orange)
            } else {
                ProgressView()
                    .frame(maxWidth: .infinity)
            }
        }
        .card()
    }

    private func reload() async {
        // берём из списка: одиночный GET /api/bots/{id} не содержит открытую позицию и живой PnL
        if let all: [Bot] = try? await APIClient.shared.get("/api/bots/"),
           let fresh = all.first(where: { $0.id == bot.id }) {
            bot = fresh
        }
        await loadTrades()
    }

    private func loadTrades() async {
        do {
            trades = try await APIClient.shared.get("/api/trades/bot/\(bot.id)")
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}

// MARK: - Шапка

private struct HeaderCard: View {
    let bot: Bot
    let openPnl: Double?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 6) {
                SideBadge(side: bot.side)
                ExchangeBadge(exchange: bot.exchange)
                Spacer()
                StatusChip(bot: bot)
            }

            Text(bot.name)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .lineLimit(2)

            HStack(alignment: .lastTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Итог за всё время")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    HeroNumber(text: bot.total_pnl.signedUsdt, color: bot.total_pnl.pnlColor)
                }
                Spacer()
                if let openPnl {
                    VStack(alignment: .trailing, spacing: 2) {
                        Text("Открыто")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Text(openPnl.signedUsdt)
                            .font(.title3.weight(.semibold))
                            .foregroundStyle(openPnl.pnlColor)
                            .monospacedDigit()
                            .contentTransition(.numericText(value: openPnl))
                            .animation(.default, value: openPnl)
                    }
                }
            }

            if let forwardTest = bot.forward_test {
                Label("Форвард-тест «\(forwardTest)» · только просмотр", systemImage: "lock.fill")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .card()
    }
}

private struct StatusChip: View {
    let bot: Bot

    var body: some View {
        let (text, color): (String, Color) =
            bot.open_position != nil ? ("в позиции", .green)
            : bot.is_active ? (Labels.botState(bot.state), .accentColor)
            : ("остановлен", .gray)
        HStack(spacing: 5) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(text)
        }
        .font(.caption.weight(.medium))
        .padding(.horizontal, 8)
        .padding(.vertical, 3)
        .background(color.opacity(0.15), in: .capsule)
    }
}

// MARK: - Позиция

private struct PositionCard: View {
    let position: OpenPosition
    let maxOrders: Int?
    let price: Double?     // живая цена из WebSocket

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            CardTitle("Открытая позиция")
            MetricsGrid {
                if let price { Metric(title: "Цена сейчас", value: price.price, color: .accentColor) }
                if let avg = position.average_price { Metric(title: "Средняя", value: avg.price) }
                if let last = position.last_order_price { Metric(title: "Посл. ордер", value: last.price) }
                if let stop = position.current_sl { Metric(title: "Стоп", value: stop.price, color: .red) }
                Metric(title: "Объём", value: position.total_size.usdt)
                Metric(title: "Ордеров", value: "\(position.order_count) из \(maxOrders ?? position.order_count)")
                Metric(title: "Открыта", value: position.opened_at.formatted(.relative(presentation: .named)))
            }
        }
        .card()
    }
}

// MARK: - График

/// Накопленный PnL по закрытым сделкам — как росла (или падала) прибыль бота.
private struct PnlChart: View {
    let points: [(date: Date, total: Double)]

    init(trades: [Trade]) {
        var total = 0.0
        points = trades.sorted { $0.closed_at < $1.closed_at }.map { trade in
            total += trade.pnl
            return (trade.closed_at, total)
        }
    }

    var body: some View {
        Chart {
            ForEach(points.indices, id: \.self) { i in
                AreaMark(x: .value("Дата", points[i].date), y: .value("PnL", points[i].total))
                    .foregroundStyle(LinearGradient(colors: [Color.accentColor.opacity(0.3), Color.accentColor.opacity(0.02)],
                                                    startPoint: .top, endPoint: .bottom))
                    .interpolationMethod(.monotone)
                LineMark(x: .value("Дата", points[i].date), y: .value("PnL", points[i].total))
                    .foregroundStyle(Color.accentColor)
                    .lineStyle(StrokeStyle(lineWidth: 2))
                    .interpolationMethod(.monotone)
            }
            RuleMark(y: .value("Ноль", 0))
                .foregroundStyle(.secondary.opacity(0.4))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 4]))
        }
        .chartYAxis {
            AxisMarks(position: .trailing) { value in
                AxisGridLine()
                AxisValueLabel {
                    if let v = value.as(Double.self) { Text(v.formatted(.number.precision(.fractionLength(0)))) }
                }
            }
        }
    }
}

// MARK: - Статистика

private struct TradeStats {
    let count: Int
    let winRate: Double
    let avgWin: Double
    let avgLoss: Double
    let profitFactor: Double?
    let maxDrawdown: Double
    let fees: Double
    let best: Double
    let worst: Double

    init(trades: [Trade]) {
        let wins = trades.filter { $0.pnl > 0 }.map(\.pnl)
        let losses = trades.filter { $0.pnl < 0 }.map(\.pnl)
        count = trades.count
        winRate = trades.isEmpty ? 0 : Double(wins.count) / Double(trades.count)
        avgWin = wins.isEmpty ? 0 : wins.reduce(0, +) / Double(wins.count)
        avgLoss = losses.isEmpty ? 0 : losses.reduce(0, +) / Double(losses.count)
        let grossLoss = abs(losses.reduce(0, +))
        profitFactor = grossLoss > 0 ? wins.reduce(0, +) / grossLoss : nil
        fees = trades.compactMap(\.fees).reduce(0, +)
        best = trades.map(\.pnl).max() ?? 0
        worst = trades.map(\.pnl).min() ?? 0

        // просадка — самое большое падение накопленного PnL от его максимума
        var total = 0.0, peak = 0.0, drawdown = 0.0
        for trade in trades.sorted(by: { $0.closed_at < $1.closed_at }) {
            total += trade.pnl
            peak = max(peak, total)
            drawdown = max(drawdown, peak - total)
        }
        maxDrawdown = drawdown
    }
}

private struct StatsCard: View {
    let stats: TradeStats

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            CardTitle("Статистика")
            MetricsGrid {
                Metric(title: "Сделок", value: "\(stats.count)")
                Metric(title: "Прибыльных", value: stats.winRate.formatted(.percent.precision(.fractionLength(0))))
                Metric(title: "Profit factor",
                       value: stats.profitFactor.map { $0.formatted(.number.precision(.fractionLength(2))) } ?? "—")
                Metric(title: "Ср. прибыль", value: stats.avgWin.signedUsdt, color: .green)
                Metric(title: "Ср. убыток", value: stats.avgLoss.signedUsdt, color: .red)
                Metric(title: "Просадка", value: (-stats.maxDrawdown).signedUsdt, color: .red)
                Metric(title: "Лучшая", value: stats.best.signedUsdt, color: stats.best.pnlColor)
                Metric(title: "Худшая", value: stats.worst.signedUsdt, color: stats.worst.pnlColor)
                Metric(title: "Комиссии", value: stats.fees.usdt)
            }
        }
        .card()
    }
}

// MARK: - Стратегия

private struct StrategyCard: View {
    let config: BotConfig

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            CardTitle("Стратегия")
            MetricsGrid {
                Metric(title: "Тип", value: Labels.botType(config.bot_type))
                Metric(title: "Вход", value: config.entryDescription)
                if let filter = trendFilter { Metric(title: "Фильтр", value: filter) }
                if let size = config.entry_size_usdt { Metric(title: "Размер входа", value: size.usdt) }
                if let leverage = config.leverage { Metric(title: "Плечо", value: "×\(leverage)") }
                if let count = config.order_count { Metric(title: "Ордеров", value: "\(count)") }
                if let step = config.step_percent, (config.order_count ?? 1) > 1 {
                    Metric(title: "Шаг", value: percent(step))
                }
                if let multiplier, multiplier != 1 {
                    Metric(title: "Множитель", value: "×" + multiplier.formatted(.number.precision(.fractionLength(0...2))))
                }
                Metric(title: "Стоп", value: config.sl_initial.map(percent) ?? "выкл")
                Metric(title: "Трейлинг", value: config.use_trailing == true
                       ? config.trailing_percent.map(percent) ?? "вкл" : "выкл")
                Metric(title: "Тейк", value: config.tp_percent.map { $0 >= 100 ? "нет" : percent($0) } ?? "—")
                if let cycle = config.cycle { Metric(title: "После выхода", value: cycle ? "снова" : "стоп") }
            }
        }
        .card()
    }

    private var trendFilter: String? {
        guard let signal = config.entry_signal, let period = signal.trend_ema_period,
              signal.type != "donchian" else { return nil }
        return "EMA\(period) \(Labels.timeframe(signal.trend_timeframe ?? "D"))"
    }

    private var multiplier: Double? {
        config.bot_type == "dca" ? config.dca_multiplier : config.pyramiding_multiplier
    }

    private func percent(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0...2))) + "%"
    }
}
