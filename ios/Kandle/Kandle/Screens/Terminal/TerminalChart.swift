import SwiftUI
import WebKit

/// График над формой ордера. Два вида, как на сайте:
/// - «Наш» — свечи монеты (с сервера), живая свеча (поток биржи), линии позиции, ордеров и лимита из формы;
///   тап по графику — цена уходит в поле лимита (на биржу ничего не шлёт);
/// - «TradingView» — их бесплатный виджет: индикаторы и рисование TradingView, но без наших ордеров.
///
/// На экране терминала график небольшой, вертикальный свайп прокручивает экран. Кнопка ⤢ открывает
/// его во весь экран — там палец двигает график во все стороны.
struct TerminalChart: View {
    let account: TradingAccount
    /// Цена лимита из формы — пунктиром на графике.
    let draftLimit: Double?
    let draftSide: String
    let onTap: ((Double) -> Void)?
    var isFullscreen = false

    @Environment(TerminalStore.self) private var terminal
    @Environment(\.dismiss) private var dismiss
    @AppStorage("terminalChartShown") private var shown = true
    @AppStorage("terminalChartTV") private var useTV = false
    /// Включённые индикаторы — ключи через запятую, как на сайте
    @AppStorage("terminalIndicators") private var indicatorsRaw = "ema:20,ema:200"
    @State private var candlesJSON: Data?
    /// Исполнения по монете — стрелки на свечах; пусто — нет сделок или биржа не ответила
    @State private var fills: [Fill] = []
    /// Чьи это сделки: "счёт|монета" — сменили монету, старые стрелки не рисуем, пока не пришли новые
    @State private var fillsOwner = ""
    @State private var error: String?
    @State private var toNow = 0
    @State private var fullscreen = false

    static let timeframes = [("1", "1м"), ("5", "5м"), ("15", "15м"), ("60", "1ч"), ("240", "4ч"), ("D", "1Д")]

    /// Тот же набор, что в терминале сайта; считает сервер (Supertrend и MRC — кодом ботов).
    static let indicatorPresets = [
        ("ema:20", "EMA 20"), ("ema:50", "EMA 50"), ("ema:200", "EMA 200"), ("bb:20:2", "Bollinger"),
        ("vwap", "VWAP"), ("st:10:3", "Supertrend"), ("mrc:200", "MRC"), ("donchian:20", "Donchian 20"),
        ("rsi:14", "RSI"), ("atr:14", "ATR"), ("cvd", "CVD"), ("big", "Крупные сделки"),
    ]

    private var indicators: Set<String> { Set(indicatorsRaw.split(separator: ",").map(String.init)) }
    /// Ключи в порядке списка — одинаковый запрос при одинаковом выборе
    private var indicatorSpec: String {
        Self.indicatorPresets.map(\.0).filter(indicators.contains).joined(separator: ",")
    }

    private func toggle(_ key: String) {
        var set = indicators
        if !set.insert(key).inserted { set.remove(key) }
        indicatorsRaw = Self.indicatorPresets.map(\.0).filter(set.contains).joined(separator: ",")
    }

    private var isOpen: Bool { shown || isFullscreen }

    var body: some View {
        VStack(spacing: 8) {
            header
            if isOpen {
                if !useTV { timeframeRow }
                chartArea
                    .frame(height: isFullscreen ? nil : 260)
                    .frame(maxHeight: isFullscreen ? .infinity : nil)
                    .clipShape(.rect(cornerRadius: 12))
            }
        }
        .task(id: loadKey) {
            guard isOpen, !useTV else { return }
            // свечи с сервера: при смене монеты/ТФ сразу, дальше раз в 5 минут (живая свеча идёт из потока)
            while !Task.isCancelled {
                await load()
                try? await Task.sleep(for: .seconds(300))
            }
        }
        // сделки: при смене монеты, счёта или позиции по ней — сразу, дальше раз в 5 минут
        .task(id: fillsKey) {
            guard isOpen, !useTV else { return }
            while !Task.isCancelled {
                await loadFills()
                try? await Task.sleep(for: .seconds(300))
            }
        }
        .fullScreenCover(isPresented: $fullscreen) {
            FullscreenChart(account: account, draftLimit: draftLimit, draftSide: draftSide, onTap: onTap)
        }
    }

    private var header: some View {
        HStack(spacing: 8) {
            if isOpen {
                Picker("График", selection: $useTV) {
                    Text("Наш").tag(false)
                    Text("TradingView").tag(true)
                }
                .pickerStyle(.segmented)
                .fixedSize()
            } else {
                Text("График").font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if isFullscreen {
                Button("Готово") { dismiss() }.fontWeight(.semibold)
            } else {
                if shown {
                    Button { fullscreen = true } label: { Image(systemName: "arrow.up.left.and.arrow.down.right") }
                }
                Button { withAnimation { shown.toggle() } } label: {
                    Image(systemName: shown ? "chevron.up" : "chevron.down")
                }
            }
        }
        .buttonStyle(.borderless)
    }

    private var timeframeRow: some View {
        @Bindable var terminal = terminal
        return HStack(spacing: 4) {
            ForEach(Self.timeframes, id: \.0) { tf, title in
                Button(title) { terminal.timeframe = tf }
                    .font(.caption.weight(terminal.timeframe == tf ? .bold : .regular))
                    .foregroundStyle(terminal.timeframe == tf ? .primary : .secondary)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 4)
                    .background(terminal.timeframe == tf ? Color(.tertiarySystemFill) : .clear, in: .capsule)
                    .buttonStyle(.plain)
            }
            Spacer()
            indicatorMenu
            Button { toNow += 1 } label: { Image(systemName: "arrow.right.to.line") }
                .buttonStyle(.borderless)
        }
    }

    private var indicatorMenu: some View {
        Menu {
            ForEach(Self.indicatorPresets, id: \.0) { key, title in
                Toggle(title, isOn: Binding(get: { indicators.contains(key) }, set: { _ in toggle(key) }))
            }
        } label: {
            Image(systemName: "chart.line.uptrend.xyaxis")
                .symbolVariant(indicators.isEmpty ? .none : .circle)
        }
        .menuActionDismissBehavior(.disabled)   // можно включить несколько подряд
        .buttonStyle(.borderless)
    }

    @ViewBuilder
    private var chartArea: some View {
        if useTV {
            TradingViewWidgetView(symbol: terminal.symbol, timeframe: terminal.timeframe, source: source,
                                  drawingTools: isFullscreen)
        } else {
            ZStack {
                TerminalChartWebView(candles: candlesJSON, bar: liveBar, levels: levelsJSON, fills: fillsJSON, toNow: toNow,
                                     verticalDrag: isFullscreen, onTap: onTap)
                if candlesJSON == nil {
                    if let error {
                        Label(error, systemImage: "exclamationmark.triangle")
                            .font(.caption)
                            .foregroundStyle(.warning)
                            .padding()
                    } else {
                        ProgressView()
                    }
                }
            }
        }
    }

    private var source: String { account.exchange == "bitget" ? "bitget" : "bybit" }
    private var loadKey: String {
        "\(terminal.symbol)|\(terminal.timeframe)|\(source)|\(isOpen)|\(useTV)|\(indicatorSpec)"
    }

    /// Глубина сделок — сколько видно свечей (500), округлённо: 7, 30 или 90 дней
    private var fillDays: Int {
        let minutes = terminal.timeframe == "D" ? 1440 : Int(terminal.timeframe) ?? 15
        let span = Double(minutes * 500) / 1440
        return span <= 7 ? 7 : span <= 30 ? 30 : 90
    }

    /// Меняется, когда по монете открылась, закрылась или изменилась позиция — тогда сделки перечитать
    private var fillsKey: String {
        let symbol = terminal.symbol
        let pos = (terminal.state?.positions ?? []).filter { $0.symbol == symbol }
            .map { "\($0.side)\($0.size)" }.joined(separator: ",")
        return "\(terminal.accountKey ?? "")|\(symbol)|\(fillDays)|\(isOpen)|\(useTV)|\(pos)"
    }

    private func loadFills() async {
        let symbol = terminal.symbol, key = terminal.accountKey
        do {
            let new = try await terminal.fills(symbol: symbol, days: fillDays)
            guard symbol == terminal.symbol, key == terminal.accountKey else { return }
            fills = new
            fillsOwner = "\(key ?? "")|\(symbol)"
        } catch {
            // нет ключа чтения или биржа не ответила — график без стрелок, свечи важнее
        }
    }

    private var fillsJSON: Data {
        guard fillsOwner == "\(terminal.accountKey ?? "")|\(terminal.symbol)" else { return Data("[]".utf8) }
        return (try? JSONEncoder().encode(fills)) ?? Data("[]".utf8)
    }

    /// Свеча из потока — только если поток про ту же монету и таймфрейм.
    private var liveBar: MarketFeed.Bar? {
        let feed = terminal.feed
        return feed.symbol == terminal.symbol && feed.timeframe == terminal.timeframe ? feed.bar : nil
    }

    private func load() async {
        let symbol = terminal.symbol, tf = terminal.timeframe, spec = indicatorSpec
        do {
            let data = try await APIClient.shared.getData(
                "/api/terminal/candles?symbol=\(symbol)&timeframe=\(tf)&bars=500&source=\(source)&indicators=\(spec)")
            struct Reply: Decodable { let candles: [MarketFeed.Bar]; let indicators: [IndicatorLine]; let big_trades: [BigTrade]? }
            struct Page: Encodable {
                let key: String; let candles: [MarketFeed.Bar]; let indicators: [IndicatorLine]; let big_trades: [BigTrade]
            }
            let reply = try JSONDecoder().decode(Reply.self, from: data)
            guard symbol == terminal.symbol, tf == terminal.timeframe, spec == indicatorSpec else { return }
            // key без индикаторов: включили индикатор — график остаётся там, куда его долистали
            candlesJSON = try JSONEncoder().encode(Page(key: "\(symbol)|\(tf)", candles: reply.candles,
                                                        indicators: reply.indicators, big_trades: reply.big_trades ?? []))
            error = nil
        } catch is CancellationError {
        } catch {
            if (error as? URLError)?.code == .cancelled { return }
            self.error = DataStore.message(error)
            if symbol != terminal.symbol || tf != terminal.timeframe { candlesJSON = nil }
        }
    }

    /// Крупная сделка Bybit: time — открытие свечи (с), price — средняя цена заявки
    struct BigTrade: Codable { let time: Int; let price: Double; let usd: Double; let buy: Bool }

    /// Линия индикатора с сервера: pane — "price" (поверх свечей) или своя панель снизу (RSI, ATR)
    struct IndicatorLine: Codable {
        struct Point: Codable { let time: Int; let value: Double }
        let key: String
        let name: String
        let pane: String
        let color: String?
        let points: [Point]
    }

    // MARK: - Линии

    struct Level: Encodable, Equatable {
        let price: Double
        let kind: String     // entry / sl / tp / order / draft — цвет выбирает страница по палитре
        let title: String
    }

    private var levels: [Level] {
        var out: [Level] = []
        let symbol = terminal.symbol
        for p in terminal.state?.positions ?? [] where p.symbol == symbol {
            out.append(Level(price: p.avg_price, kind: "entry", title: "вход \(p.side)"))
            if let sl = p.stop_loss { out.append(Level(price: sl, kind: "sl", title: "стоп")) }
            if let tp = p.take_profit { out.append(Level(price: tp, kind: "tp", title: "тейк")) }
        }
        for o in terminal.state?.orders ?? [] where o.symbol == symbol {
            // стоп и тейк позиции уже нарисованы линиями позиции
            if o.kind == "StopLoss" || o.kind == "TakeProfit" { continue }
            if let price = [o.price, o.trigger_price].compactMap({ $0 }).first(where: { $0 > 0 }) {
                out.append(Level(price: price, kind: "order", title: o.title.lowercased()))
            }
        }
        if let draftLimit {
            out.append(Level(price: draftLimit, kind: "draft", title: "лимит \(draftSide)"))
        }
        return out
    }

    private var levelsJSON: Data { (try? JSONEncoder().encode(levels)) ?? Data("[]".utf8) }
}

// MARK: - Встроенная страница

/// WKWebView с Chart/terminal.html. Отдаёт странице только то, что изменилось.
struct TerminalChartWebView: UIViewRepresentable {
    let candles: Data?
    let bar: MarketFeed.Bar?
    let levels: Data
    let fills: Data
    let toNow: Int
    /// Во весь экран — палец двигает график и по вертикали; на экране терминала — нет (там свайп листает экран).
    var verticalDrag = false
    let onTap: ((Double) -> Void)?

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        let messages = WeakHandler(context.coordinator)   // через прокладку: иначе страница держит координатор вечно
        config.userContentController.add(messages, name: "tap")
        config.userContentController.add(messages, name: "ready")
        let web = WKWebView(frame: .zero, configuration: config)
        web.isOpaque = false
        web.backgroundColor = .black
        web.scrollView.isScrollEnabled = false
        web.scrollView.bounces = false
        context.coordinator.web = web
        if let url = Bundle.main.url(forResource: "terminal", withExtension: "html") {
            web.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
        }
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {
        context.coordinator.onTap = onTap
        context.coordinator.verticalDrag = verticalDrag
        context.coordinator.apply(candles: candles, bar: bar, levels: levels, fills: fills, toNow: toNow)
    }

    static func dismantleUIView(_ web: WKWebView, coordinator: Coordinator) {
        web.configuration.userContentController.removeAllScriptMessageHandlers()
    }

    final class Coordinator: NSObject, WKScriptMessageHandler {
        weak var web: WKWebView?
        var onTap: ((Double) -> Void)?
        var verticalDrag = false
        private var ready = false
        private var shownCandles: Data?
        private var shownBar: MarketFeed.Bar?
        private var shownLevels: Data?
        private var shownFills: Data?
        private var shownToNow = 0
        private var pending: (candles: Data?, bar: MarketFeed.Bar?, levels: Data, fills: Data, toNow: Int)?

        func apply(candles: Data?, bar: MarketFeed.Bar?, levels: Data, fills: Data, toNow: Int) {
            guard ready, let web else { pending = (candles, bar, levels, fills, toNow); return }
            if let candles, candles != shownCandles {
                shownCandles = candles
                shownLevels = nil      // график пересоздан — линии и стрелки заново
                shownFills = nil
                web.evaluateJavaScript("setVertical(\(verticalDrag)); setCandles(\(String(decoding: candles, as: UTF8.self)), \(ChartPalette.json))")
            }
            if levels != shownLevels {
                shownLevels = levels
                web.evaluateJavaScript("setLevels(\(String(decoding: levels, as: UTF8.self)))")
            }
            if fills != shownFills {
                shownFills = fills
                web.evaluateJavaScript("setFills(\(String(decoding: fills, as: UTF8.self)))")
            }
            if let bar, bar != shownBar, let json = try? JSONEncoder().encode(bar) {
                shownBar = bar
                web.evaluateJavaScript("updateBar(\(String(decoding: json, as: UTF8.self)))")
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
                if let p = pending { pending = nil; apply(candles: p.candles, bar: p.bar, levels: p.levels, fills: p.fills, toNow: p.toNow) }
            case "tap":
                if let price = (message.body as? NSNumber)?.doubleValue, price > 0 { onTap?(price) }
            default:
                break
            }
        }
    }

    private final class WeakHandler: NSObject, WKScriptMessageHandler {
        weak var target: WKScriptMessageHandler?
        init(_ target: WKScriptMessageHandler) { self.target = target }
        func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
            target?.userContentController(c, didReceive: m)
        }
    }
}

// MARK: - Во весь экран

/// График во весь экран: палец двигает его во все стороны, щипок — масштаб.
/// Тап по нашему графику так же ставит цену в лимит — закрыли, и она уже в форме.
private struct FullscreenChart: View {
    let account: TradingAccount
    let draftLimit: Double?
    let draftSide: String
    let onTap: ((Double) -> Void)?

    @Environment(TerminalStore.self) private var terminal

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Text(terminal.symbol).font(.headline)
                if let ticker = terminal.ticker {
                    Text(ticker.last.price).font(.headline).monospacedDigit()
                }
            }
            TerminalChart(account: account, draftLimit: draftLimit, draftSide: draftSide, onTap: onTap,
                          isFullscreen: true)
        }
        .padding(.horizontal, 8)
        .background(Color.black)
        .onAppear { terminal.chartFullscreen = true }
        .onDisappear { terminal.chartFullscreen = false }
    }
}

// MARK: - Виджет TradingView

/// Бесплатный виджет TradingView (без договора), как на сайте: их индикаторы и рисование,
/// но без наших ордеров и ботов. Грузится с серверов TradingView, нужен интернет.
struct TradingViewWidgetView: UIViewRepresentable {
    let symbol: String
    let timeframe: String
    let source: String
    /// Панель рисования слева — только во весь экран: в маленьком окне она съедает график.
    var drawingTools = false

    func makeUIView(context: Context) -> WKWebView {
        let web = WKWebView()
        web.isOpaque = false
        web.backgroundColor = .black
        web.scrollView.isScrollEnabled = false
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {
        let key = "\(source)|\(symbol)|\(timeframe)|\(drawingTools)"
        guard context.coordinator.shownKey != key else { return }
        context.coordinator.shownKey = key
        web.loadHTMLString(Self.html(symbol: symbol, timeframe: timeframe, source: source, drawingTools: drawingTools),
                           baseURL: nil)
    }

    func makeCoordinator() -> Coordinator { Coordinator() }
    final class Coordinator { var shownKey: String? }

    static func html(symbol: String, timeframe: String, source: String, drawingTools: Bool) -> String {
        let exchange = source == "bitget" ? "BITGET" : "BYBIT"
        let interval = ["1", "3", "5", "15", "30", "60", "120", "240", "D"].contains(timeframe) ? timeframe : "15"
        return """
        <!DOCTYPE html><html><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
        <style>html,body,#tv{margin:0;padding:0;height:100%;background:#000;overflow:hidden}</style>
        </head><body><div id="tv"></div>
        <script src="https://s3.tradingview.com/tv.js"></script>
        <script>
        new TradingView.widget({container_id: "tv", symbol: "\(exchange):\(symbol).P", interval: "\(interval)",
          theme: "dark", locale: "ru", timezone: "Etc/UTC", autosize: true, style: "1",
          allow_symbol_change: false, hide_side_toolbar: \(!drawingTools), withdateranges: \(drawingTools)});
        </script></body></html>
        """
    }
}
