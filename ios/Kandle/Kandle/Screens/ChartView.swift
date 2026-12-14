import SwiftUI
import WebKit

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
                    if !scene.levelRows.isEmpty {
                        ForEach(scene.levelRows.indices, id: \.self) { i in
                            let row = scene.levelRows[i]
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
                HStack(spacing: 4) { MarkerSymbol(kind: .signal, color: Palette.signal); Text("сигнал") }
                HStack(spacing: 4) { MarkerSymbol(kind: .exit, color: Palette.up); Text("выход") }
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

// MARK: - Встроенная страница с графиком

/// WKWebView с Chart/chart.html. Swift → страница: render(данные), updatePrice(цена), scrollToNow().
/// Страница → Swift: hover (свеча под пальцем), ready (страница загрузилась).
private struct ChartWebView: UIViewRepresentable {
    let json: Data
    let price: Double?
    let toNow: Int
    @Binding var hoverTime: Int?

    func makeCoordinator() -> Coordinator { Coordinator(hoverTime: $hoverTime) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        let messages = WeakHandler(context.coordinator)     // через прокладку: иначе страница держит координатор вечно
        config.userContentController.add(messages, name: "hover")
        config.userContentController.add(messages, name: "ready")
        let web = WKWebView(frame: .zero, configuration: config)
        web.isOpaque = false
        web.backgroundColor = .black
        web.scrollView.isScrollEnabled = false              // жесты — графику, страница не прокручивается
        web.scrollView.bounces = false
        context.coordinator.web = web
        if let url = Bundle.main.url(forResource: "chart", withExtension: "html") {
            web.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
        }
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {
        context.coordinator.hoverTime = $hoverTime
        context.coordinator.apply(json: json, price: price, toNow: toNow)
    }

    static func dismantleUIView(_ web: WKWebView, coordinator: Coordinator) {
        web.configuration.userContentController.removeAllScriptMessageHandlers()
    }

    final class Coordinator: NSObject, WKScriptMessageHandler {
        var hoverTime: Binding<Int?>
        weak var web: WKWebView?
        private var ready = false
        private var shownJSON: Data?
        private var shownPrice: Double?
        private var shownToNow = 0
        private var pending: (json: Data, price: Double?, toNow: Int)?

        init(hoverTime: Binding<Int?>) { self.hoverTime = hoverTime }

        /// Отдаём странице только то, что изменилось: новые данные — перерисовка, новая цена — одна свеча.
        func apply(json: Data, price: Double?, toNow: Int) {
            guard ready, let web else { pending = (json, price, toNow); return }
            if json != shownJSON {
                shownJSON = json
                // JSON — валидный JavaScript-литерал, вставляем как есть
                web.evaluateJavaScript("render(\(String(decoding: json, as: UTF8.self)))")
            }
            if let price, price != shownPrice {
                shownPrice = price
                web.evaluateJavaScript("updatePrice(\(price))")
            }
            if toNow != shownToNow {
                shownToNow = toNow
                web.evaluateJavaScript("scrollToNow()")
            }
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            switch message.name {
            case "ready":
                ready = true
                if let p = pending { pending = nil; apply(json: p.json, price: p.price, toNow: p.toNow) }
            case "hover":
                let t = (message.body as? NSNumber)?.intValue
                if hoverTime.wrappedValue != t { hoverTime.wrappedValue = t }
            default:
                break
            }
        }
    }

    /// WKUserContentController держит обработчик сильной ссылкой; прокладка держит координатор слабо.
    private final class WeakHandler: NSObject, WKScriptMessageHandler {
        weak var target: WKScriptMessageHandler?
        init(_ target: WKScriptMessageHandler) { self.target = target }
        func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
            target?.userContentController(c, didReceive: m)
        }
    }
}

// MARK: - Строка над графиком: цены выбранной (или последней) свечи

private struct CandleInfo: View {
    let candle: Candle?
    let previous: Candle?

    var body: some View {
        if let candle {
            let change = previous.map { (candle.close - $0.close) / $0.close * 100 } ?? 0
            HStack(spacing: 10) {
                Text(candle.date.formatted(.dateTime.day().month(.abbreviated).hour().minute()))
                    .foregroundStyle(.secondary)
                item("O", candle.open)
                item("H", candle.high)
                item("L", candle.low)
                item("C", candle.close)
                Text(String(format: "%+.2f%%", change))
                    .foregroundStyle(change >= 0 ? Palette.up : Palette.down)
            }
            .font(.system(size: 10).monospacedDigit())
            .lineLimit(1)
            .minimumScaleFactor(0.7)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func item(_ title: String, _ value: Double) -> some View {
        HStack(spacing: 2) {
            Text(title).foregroundStyle(.tertiary)
            Text(value.price)
        }
    }
}

// MARK: - Значки на графике

private struct MarkerSymbol: View {
    let kind: ChartScene.Marker.Kind
    let color: Color

    var body: some View {
        switch kind {
        case .order(let buy):
            Image(systemName: buy ? "arrowtriangle.up.fill" : "arrowtriangle.down.fill")
                .font(.system(size: 9))
                .foregroundStyle(color)
        case .exit:
            RoundedRectangle(cornerRadius: 1.5)
                .fill(color)
                .frame(width: 7, height: 7)
        case .signal:
            Circle()
                .fill(color)
                .frame(width: 5, height: 5)
        }
    }
}

// MARK: - Подготовка данных для отрисовки

/// Всё, что рисуем, собранное один раз при загрузке, а не на каждый кадр.
struct ChartScene {
    struct LineLook {
        let color: Color
        let width: CGFloat
        let dotted: Bool
        let step: Bool
        var stroke: StrokeStyle { StrokeStyle(lineWidth: width, dash: dotted ? [2, 3] : []) }
    }

    struct LinePoint: Identifiable {
        let id: Int
        let series: String
        let date: Date
        let value: Double
        let look: LineLook
    }

    struct Level: Identifiable {
        let id: Int
        let price: Double
        let title: String
        let color: Color
        let dotted: Bool
    }

    struct Marker: Identifiable {
        enum Kind { case order(buy: Bool), exit, signal }
        let id: Int
        let date: Date
        let price: Double
        let kind: Kind
        let color: Color
        let label: String?
        let labelBelow: Bool
    }

    struct Event {
        let text: String
        let color: Color
    }

    var linePoints: [LinePoint] = []
    var levels: [Level] = []
    var levelRows: [Level] = []
    var markers: [Marker] = []
    var events: [Int: [Event]] = [:]          // начало свечи → что на ней произошло
    var legend: [(title: String, color: Color)] = []
    private var botOrder: [Int] = []

    static let empty = ChartScene()
    private init() {}

    func botColor(_ id: Int) -> Color {
        let i = botOrder.firstIndex(of: id) ?? 0
        return Palette.bots[i % Palette.bots.count]
    }

    private func botName(_ id: Int, in chart: BotsChart) -> String {
        chart.bots.first { $0.id == id }?.name ?? "бот \(id)"
    }

    init(_ chart: BotsChart) {
        botOrder = chart.bots.map(\.id)
        let bar = chart.barSeconds
        func date(_ t: Int) -> Date { Date(timeIntervalSince1970: TimeInterval(t)) }
        func addEvent(_ time: Int, _ text: String, _ color: Color) {
            events[chart.barTime(time), default: []].append(Event(text: text, color: color))
        }
        let clock = Date.FormatStyle.dateTime.hour().minute()

        // Индикаторы. Одинаковые у нескольких ботов (та же сторона и параметры) рисуем один раз.
        var drawnOverlays = Set<String>()
        var legendSeen = Set<String>()
        var signalSeen = Set<String>()
        for b in chart.bots {
            guard let overlay = b.overlay else { continue }
            let key = b.side + overlay.lines.map { "\($0.id):\($0.points.first?.value ?? 0)" }.joined(separator: ",")
            guard drawnOverlays.insert(key).inserted else { continue }
            for line in overlay.lines where !line.points.isEmpty {
                let look = LineLook(color: Palette.line(line.id),
                                    width: line.id == "trend_ema_slow" || line.id.hasPrefix("st_") ? 1.6 : 1,
                                    dotted: line.id == "mrc_up1" || line.id == "mrc_lo1",
                                    step: line.style == "step")
                // разрыв в точках (Supertrend сменил сторону, прогрев) — новая серия, иначе Charts соединит через пропуск
                var run = 0
                var prev: Int?
                for p in line.points {
                    if let prev, p.time - prev > bar { run += 1 }
                    prev = p.time
                    linePoints.append(LinePoint(id: linePoints.count, series: "\(key)|\(line.id)|\(run)",
                                                date: date(p.time), value: p.value, look: look))
                }
                // в легенду: Supertrend одной строкой, остальные — по имени
                let title = line.id.hasPrefix("st_") ? String(line.name.dropLast(2)) : line.name
                if legendSeen.insert(title).inserted { legend.append((title, look.color)) }
            }
            for s in overlay.signals {
                guard signalSeen.insert("\(b.side)-\(s.time)-\(s.kind)").inserted else { continue }
                let below = (s.kind == "entry") == (b.side == "LONG")
                markers.append(Marker(id: markers.count, date: date(s.time), price: s.price, kind: .signal,
                                      color: Palette.signal, label: nil, labelBelow: below))
                addEvent(s.time, "Сигнал \(s.kind == "entry" ? "входа" : "выхода") \(b.side): \(s.reason)", Palette.signal)
            }
        }

        // Что боты сделали на самом деле
        for o in chart.orders {
            let buy = o.side.uppercased() == "BUY"
            let color = botColor(o.bot_id)
            markers.append(Marker(id: markers.count, date: date(chart.barTime(o.time)), price: o.price,
                                  kind: .order(buy: buy), color: color, label: "#\(o.order_number)", labelBelow: buy))
            addEvent(o.time, "\(date(o.time).formatted(clock)) \(botName(o.bot_id, in: chart)): ордер #\(o.order_number) \(o.side) по \(o.price.price)", color)
        }
        for x in chart.exits {
            let color = x.pnl >= 0 ? Palette.up : Palette.down
            let pnl = String(format: "%+.1f$", x.pnl)
            markers.append(Marker(id: markers.count, date: date(chart.barTime(x.time)), price: x.price, kind: .exit,
                                  color: color, label: pnl, labelBelow: false))
            addEvent(x.time, "\(date(x.time).formatted(clock)) \(botName(x.bot_id, in: chart)): выход (\(Labels.exitReason(x.reason))) по \(x.price.price), \(pnl) (\(String(format: "%+.2f%%", x.pnl_percent))), ордеров \(x.total_orders)", color)
        }

        // Уровни открытых позиций
        let several = chart.open_positions.count > 1
        for p in chart.open_positions {
            let color = botColor(p.bot_id)
            let who = several ? botName(p.bot_id, in: chart) + " · " : ""
            func add(_ price: Double?, _ title: String, _ c: Color, dotted: Bool = false, row: Bool = true) {
                guard let price else { return }
                let level = Level(id: levels.count, price: price, title: who + title, color: c, dotted: dotted)
                levels.append(level)
                if row { levelRows.append(level) }
            }
            add(p.average_price, "средняя", color)
            add(p.current_sl, "стоп", Palette.down)
            add(p.take_profit, "тейк", Palette.up)
            add(p.trailing_from, "трейлинг отсюда", Palette.trailing, dotted: true)
            for o in p.planned_orders ?? [] {
                add(o.price, "ордер #\(o.number) · \(o.size_usdt.usdt)", color, dotted: true)
            }
        }
    }
}

// MARK: - Цвета (как на сайте)

private enum Palette {
    static let up = Color(hex: 0x16A34A)
    static let down = Color(hex: 0xDC2626)
    static let signal = Color(hex: 0xEAB308)
    static let trailing = Color(hex: 0xF59E0B)
    static let bots: [Color] = [0x38BDF8, 0xF59E0B, 0xA78BFA, 0xF472B6, 0x34D399, 0xFB7185, 0xFACC15, 0x60A5FA]
        .map { Color(hex: $0) }

    static func line(_ id: String) -> Color {
        let hex: UInt32 = switch id {
        case "st_up", "donchian_entry": 0x22C55E
        case "st_down", "donchian_exit": 0xEF4444
        case "trend_ema_slow": 0xF8FAFC
        case "trend_ema_fast": 0xE879F9
        case "mrc_mean": 0xE5E7EB
        case "mrc_up1", "mrc_lo1": 0x64748B
        case "mrc_up2": 0xF97316
        case "mrc_lo2": 0x22D3EE
        default: 0x9CA3AF
        }
        return Color(hex: hex)
    }
}

private extension Color {
    /// Цвет из шестнадцатеричного кода, как в CSS: 0x22C55E.
    init(hex: UInt32) {
        self.init(red: Double((hex >> 16) & 0xFF) / 255,
                  green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255)
    }
}
