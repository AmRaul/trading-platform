import SwiftUI
import WebKit

/// График над формой ордера: свечи монеты (с сервера), живая свеча (поток биржи), линии позиции,
/// ордеров и лимита из формы. Тап по графику — цена уходит в поле лимита (на биржу ничего не шлёт).
/// Сворачивается, чтобы форма и стакан помещались на экране.
struct TerminalChart: View {
    let account: TradingAccount
    /// Цена лимита из формы — пунктиром на графике.
    let draftLimit: Double?
    let draftSide: String
    let onTap: ((Double) -> Void)?

    @Environment(TerminalStore.self) private var terminal
    @AppStorage("terminalChartShown") private var shown = true
    @State private var candlesJSON: Data?
    @State private var error: String?
    @State private var toNow = 0

    static let timeframes = [("1", "1м"), ("5", "5м"), ("15", "15м"), ("60", "1ч"), ("240", "4ч"), ("D", "1Д")]

    var body: some View {
        @Bindable var terminal = terminal
        VStack(spacing: 8) {
            HStack(spacing: 4) {
                if shown {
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
                    Button { toNow += 1 } label: { Image(systemName: "arrow.right.to.line") }
                        .buttonStyle(.borderless)
                } else {
                    Text("График").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                }
                Button { withAnimation { shown.toggle() } } label: {
                    Image(systemName: shown ? "chevron.up" : "chevron.down")
                }
                .buttonStyle(.borderless)
            }
            if shown {
                ZStack {
                    TerminalChartWebView(candles: candlesJSON, bar: liveBar, levels: levelsJSON, toNow: toNow, onTap: onTap)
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
                .frame(height: 260)
                .clipShape(.rect(cornerRadius: 12))
            }
        }
        .task(id: loadKey) {
            guard shown else { return }
            // свечи с сервера: при смене монеты/ТФ сразу, дальше раз в 5 минут (живая свеча идёт из потока)
            while !Task.isCancelled {
                await load()
                try? await Task.sleep(for: .seconds(300))
            }
        }
    }

    private var source: String { account.exchange == "bitget" ? "bitget" : "bybit" }
    private var loadKey: String { "\(terminal.symbol)|\(terminal.timeframe)|\(source)|\(shown)" }

    /// Свеча из потока — только если поток про ту же монету и таймфрейм.
    private var liveBar: MarketFeed.Bar? {
        let feed = terminal.feed
        return feed.symbol == terminal.symbol && feed.timeframe == terminal.timeframe ? feed.bar : nil
    }

    private func load() async {
        let symbol = terminal.symbol, tf = terminal.timeframe
        do {
            let data = try await APIClient.shared.getData(
                "/api/terminal/candles?symbol=\(symbol)&timeframe=\(tf)&bars=500&source=\(source)")
            struct Reply: Decodable { let candles: [MarketFeed.Bar] }
            struct Page: Encodable { let key: String; let candles: [MarketFeed.Bar] }
            let reply = try JSONDecoder().decode(Reply.self, from: data)
            guard symbol == terminal.symbol, tf == terminal.timeframe else { return }
            candlesJSON = try JSONEncoder().encode(Page(key: "\(symbol)|\(tf)", candles: reply.candles))
            error = nil
        } catch is CancellationError {
        } catch {
            if (error as? URLError)?.code == .cancelled { return }
            self.error = DataStore.message(error)
            if symbol != terminal.symbol || tf != terminal.timeframe { candlesJSON = nil }
        }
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
    let toNow: Int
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
        context.coordinator.apply(candles: candles, bar: bar, levels: levels, toNow: toNow)
    }

    static func dismantleUIView(_ web: WKWebView, coordinator: Coordinator) {
        web.configuration.userContentController.removeAllScriptMessageHandlers()
    }

    final class Coordinator: NSObject, WKScriptMessageHandler {
        weak var web: WKWebView?
        var onTap: ((Double) -> Void)?
        private var ready = false
        private var shownCandles: Data?
        private var shownBar: MarketFeed.Bar?
        private var shownLevels: Data?
        private var shownToNow = 0
        private var pending: (candles: Data?, bar: MarketFeed.Bar?, levels: Data, toNow: Int)?

        func apply(candles: Data?, bar: MarketFeed.Bar?, levels: Data, toNow: Int) {
            guard ready, let web else { pending = (candles, bar, levels, toNow); return }
            if let candles, candles != shownCandles {
                shownCandles = candles
                shownLevels = nil      // график пересоздан — линии заново
                web.evaluateJavaScript("setCandles(\(String(decoding: candles, as: UTF8.self)), \(ChartPalette.json))")
            }
            if levels != shownLevels {
                shownLevels = levels
                web.evaluateJavaScript("setLevels(\(String(decoding: levels, as: UTF8.self)))")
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
                if let p = pending { pending = nil; apply(candles: p.candles, bar: p.bar, levels: p.levels, toNow: p.toNow) }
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
