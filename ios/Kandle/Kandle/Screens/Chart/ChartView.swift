import SwiftUI

/// График монеты бота: свечи Bybit, индикаторы его стратегии, сигналы, реальные ордера и выходы,
/// уровни открытой позиции. Данные — GET /api/analytics/chart (тот же, что у сайта /chart).
///
/// Рисует TradingView lightweight-charts — та же библиотека, что на сайте, лежит внутри приложения
/// (Chart/lightweight-charts.js + Chart/chart.html) и показывается во встроенном браузере WKWebView.
/// Жесты библиотеки: влево-вправо — листать, щипок — масштаб, вверх-вниз — цены,
/// двойной тап по шкале цен — вернуть авто-масштаб, удержание пальца — перекрестие и события свечи.
struct ChartView: View {
    let bot: Bot
    @Environment(LiveUpdates.self) private var live

    @State private var timeframe: String
    @State private var allBots = false
    @State private var raw: Data?                 // ответ сервера как есть — уходит в страницу графика
    @State private var data: BotsChart?           // он же, разобранный, — для панели снизу
    @State private var scene = ChartScene.empty
    @State private var error: String?
    @State private var hoverTime: Int?            // свеча под пальцем (начало, UTC)
    @State private var toNow = 0                  // нажали «к последним свечам»

    init(bot: Bot) {
        self.bot = bot
        // по умолчанию — ТФ сигнала бота: только на нём сервер считает индикаторы
        _timeframe = State(initialValue: bot.config?.entry_signal?.timeframe ?? "15")
    }

    var body: some View {
        VStack(spacing: 0) {
            Picker("Таймфрейм", selection: $timeframe) {
                ForEach(timeframes, id: \.self) { tf in
                    Text(Labels.timeframe(tf)).tag(tf)
                }
            }
            .pickerStyle(.segmented)
            .padding(.horizontal, 16)
            .padding(.bottom, 8)

            if let data, let raw, !data.candles.isEmpty {
                CandleInfo(candle: shownCandle, previous: previousCandle)
                    .padding(.horizontal, 16)
                    .padding(.bottom, 4)
                ChartWebView(json: raw, price: live.prices[bot.symbol], toNow: toNow, hoverTime: $hoverTime)
                    .frame(maxHeight: .infinity)
                    .overlay(alignment: .bottomLeading) {
                        Button("К последним", systemImage: "arrow.right.to.line") { toNow += 1 }
                            .font(.caption2)
                            .buttonStyle(.bordered)
                            .controlSize(.mini)
                            .padding(.leading, 8)
                            .padding(.bottom, 30)
                    }
                bottomPanel
            } else if let error {
                ContentUnavailableView("Нет графика", systemImage: "chart.xyaxis.line", description: Text(error))
                    .frame(maxHeight: .infinity)
            } else {
                ProgressView()
                    .frame(maxHeight: .infinity)
            }
        }
        .background(Color(.systemGroupedBackground))
        .navigationTitle(bot.symbol)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Toggle("Все боты по \(bot.symbol)", isOn: $allBots)
                } label: {
                    Image(systemName: allBots ? "person.3.fill" : "person.3")
                }
            }
            ToolbarItem(placement: .topBarTrailing) { LiveBadge() }
        }
        .sensoryFeedback(.selection, trigger: hoverTime) { _, new in new != nil }
        .task(id: requestPath) {
            live.watch([bot.symbol])
            // свечи и события перечитываем раз в минуту, пока экран открыт; цену между ними двигает WebSocket
            while !Task.isCancelled {
                await load()
                try? await Task.sleep(for: .seconds(60))
            }
        }
        .onChange(of: live.botsVersion) { Task { await load() } }
    }

    // MARK: - Нижняя панель: события выбранной свечи, уровни, легенда

    private var bottomPanel: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                if let hoverTime, let data {
                    let events = scene.events[data.barTime(hoverTime)] ?? []
                    if events.isEmpty {
                        Text("На этой свече событий нет").font(.caption).foregroundStyle(.secondary)
                    }
                    ForEach(events.indices, id: \.self) { i in
                        Label { Text(events[i].text) } icon: { Circle().fill(events[i].color).frame(width: 6) }
                            .font(.caption)
                    }
                } else {
                    if !scene.levels.isEmpty {
                        ForEach(scene.levels.indices, id: \.self) { i in
                            let row = scene.levels[i]
                            HStack {
                                Circle().fill(row.color).frame(width: 6)
                                Text(row.title).foregroundStyle(.secondary)
                                Spacer()
                                Text(row.price.price).monospacedDigit()
                            }
                            .font(.caption)
                        }
                        Divider()
                    }
                    legend
                    Text("Удержи палец на графике — события свечи. Двойной тап по ценам справа — авто-масштаб.")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14)
        }
        .frame(height: 150)
        .background(Color(.secondarySystemGroupedBackground), in: .rect(cornerRadius: 20))
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }

    private var legend: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(scene.legend.indices, id: \.self) { i in
                let item = scene.legend[i]
                HStack(spacing: 6) {
                    Capsule().fill(item.color).frame(width: 14, height: 3)
                    Text(item.title)
                }
                .font(.caption)
            }
            ForEach(data?.bots ?? []) { b in
                HStack(spacing: 6) {
                    MarkerSymbol(kind: .order(buy: b.side == "LONG"), color: scene.botColor(b.id))
                    Text(b.name).lineLimit(1)
                    if let note = b.overlay_note {
                        Text("· \(note)").foregroundStyle(.secondary).lineLimit(1)
                    }
                }
                .font(.caption)
            }
            HStack(spacing: 12) {
                HStack(spacing: 4) { MarkerSymbol(kind: .signal, color: ChartPalette.color(ChartPalette.signal)); Text("сигнал") }
                HStack(spacing: 4) { MarkerSymbol(kind: .exit, color: ChartPalette.color(ChartPalette.profit)); Text("выход") }
            }
            .font(.caption)
            .foregroundStyle(.secondary)
        }
    }

    // MARK: - Данные

    private var timeframes: [String] {
        var list = ["5", "15", "60", "240", "D"]
        if let own = bot.config?.entry_signal?.timeframe, !list.contains(own) {
            list.append(own)
            list.sort { minutes($0) < minutes($1) }
        }
        return list
    }

    private func minutes(_ tf: String) -> Int { tf == "D" ? 1440 : Int(tf) ?? 15 }

    /// Около 1000 свечей на любом ТФ (листать есть куда), но не больше 60 дней — предел сервера.
    private var requestPath: String {
        let hours = min(1440, max(6, 1000 * minutes(timeframe) / 60))
        let who = allBots ? "symbol=\(bot.symbol)" : "bot_ids=\(bot.id)"
        return "/api/analytics/chart?\(who)&timeframe=\(timeframe)&hours=\(hours)"
    }

    private func load() async {
        let path = requestPath
        do {
            let bytes = try await APIClient.shared.getData(path)
            let fresh = try JSONDecoder.kandle.decode(BotsChart.self, from: bytes)
            guard path == requestPath else { return }       // пока грузили, переключили ТФ
            raw = bytes
            data = fresh
            scene = ChartScene(fresh)
            error = nil
        } catch is CancellationError {
        } catch {
            if data == nil { self.error = error.localizedDescription }
        }
    }

    private var shownCandle: Candle? {
        guard let data else { return nil }
        guard let hoverTime else { return data.candles.last }
        return data.candles.last { $0.time <= hoverTime }
    }

    private var previousCandle: Candle? {
        guard let data, let shown = shownCandle,
              let i = data.candles.firstIndex(where: { $0.time == shown.time }), i > 0 else { return nil }
        return data.candles[i - 1]
    }
}
