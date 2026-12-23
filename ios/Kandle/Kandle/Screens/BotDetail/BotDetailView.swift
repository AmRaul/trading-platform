import SwiftUI

struct BotDetailView: View {
    /// Бот из списка — на случай, если в хранилище его ещё нет; дальше берём свежего из хранилища.
    let initial: Bot
    @Environment(LiveUpdates.self) private var live
    @Environment(DataStore.self) private var store

    init(bot: Bot) { initial = bot }

    /// Свежая версия бота: хранилище перечитывается после действий и событий WebSocket.
    private var bot: Bot { store.bot(id: initial.id) ?? initial }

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

                if bot.isBasket, let basket = bot.basket {
                    BasketCard(basket: basket)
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
            live.watch([bot.symbol] + (bot.basket?.legs?.map(\.symbol) ?? []))
            if trades == nil { await loadTrades() }
        }
        // бота перечитывает хранилище; здесь — только его сделки
        .onChange(of: live.botsVersion) { Task { await loadTrades() } }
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
                    .foregroundStyle(.warning)
            } else {
                ProgressView()
                    .frame(maxWidth: .infinity)
            }
        }
        .card()
    }

    private func reload() async {
        // из списка: одиночный GET /api/bots/{id} не содержит открытую позицию и живой PnL
        await store.loadBots()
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
