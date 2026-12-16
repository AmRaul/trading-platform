import Foundation
import Observation

/// Живой рынок одной монеты напрямую с публичного WebSocket биржи: стакан и последняя цена.
/// Без ключей и без нашего сервера — как сайт (frontend/app/terminal/marketFeeds.ts).
///
/// Протокол:
/// - Bybit: `orderbook.200.SYMBOL` (снимок, потом изменения), `tickers.SYMBOL` (цена, изменение за сутки),
///   `kline.ТФ.SYMBOL` (текущая свеча графика);
/// - Bitget: каналы `books`, `ticker` и `candle15m`…, ответ на ping — строка "pong".
///
/// Стакан меняется каждые 20–100 мс — экран перерисовываем не чаще 4 раз в секунду.
/// Обрыв — переподключение через 2 с (у Bybit — по запасному адресу); после него приходит новый снимок.
@Observable
final class MarketFeed {
    struct Level: Equatable { let price: Double; let size: Double }
    /// Свеча: начало в секундах UTC.
    struct Bar: Equatable, Codable {
        let time: Int
        let open, high, low, close: Double
        var volume: Double? = nil   // объём в монетах — гистограмма и строка над графиком
    }

    private(set) var bids: [Level] = []      // по убыванию цены
    private(set) var asks: [Level] = []      // по возрастанию цены
    private(set) var last: Double?
    private(set) var changePercent: Double?
    private(set) var isLive = false
    /// Цена выросла (+1) / упала (−1) с прошлого тика — для цвета.
    private(set) var direction = 0
    private(set) var symbol = ""
    private(set) var source = "bybit"
    private(set) var timeframe = "15"
    /// Текущая свеча таймфрейма графика — двигает последнюю свечу на графике.
    private(set) var bar: Bar?

    /// Уровней на сторону: 200 — чтобы при группировке по 10–100 шагов осталось что показать
    /// (у BTC 50 уровней по 0.1 $ — это всего 5 $ цены).
    static let depth = 200

    @ObservationIgnored private var bidMap: [Double: Double] = [:]
    @ObservationIgnored private var askMap: [Double: Double] = [:]
    @ObservationIgnored private var dirty = false
    @ObservationIgnored private var pendingBar: Bar?
    @ObservationIgnored private var loop: Task<Void, Never>?
    @ObservationIgnored private var socket: URLSessionWebSocketTask?

    // MARK: - Управление

    /// Подключиться к монете (или переключиться). Повторный вызов с теми же параметрами ничего не делает.
    func start(symbol: String, source: String, timeframe: String = "15") {
        if loop != nil && symbol == self.symbol && source == self.source && timeframe == self.timeframe { return }
        stop()
        self.symbol = symbol
        self.source = source
        self.timeframe = timeframe
        loop = Task { await run() }
    }

    func stop() {
        loop?.cancel()
        loop = nil
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        isLive = false
        bids = []; asks = []; bidMap = [:]; askMap = [:]
        last = nil; changePercent = nil; direction = 0
        bar = nil; pendingBar = nil
    }

    // MARK: - Цикл подключения

    private var urls: [String] {
        source == "bitget"
            ? ["wss://ws.bitget.com/v2/ws/public"]
            // bytick — запасной адрес Bybit: в некоторых сетях stream.bybit.com не открывается
            : ["wss://stream.bybit.com/v5/public/linear", "wss://stream.bytick.com/v5/public/linear"]
    }

    private func run() async {
        var urlIndex = 0
        while !Task.isCancelled {
            let opened = await connect(urls[urlIndex])
            isLive = false
            if Task.isCancelled { break }
            if !opened { urlIndex = (urlIndex + 1) % urls.count }
            try? await Task.sleep(for: .seconds(2))
        }
    }

    /// Одно соединение: подписка, ping, приём до обрыва. true — соединение успело открыться.
    private func connect(_ address: String) async -> Bool {
        guard let url = URL(string: address) else { return false }
        let ws = URLSession.shared.webSocketTask(with: url)
        socket = ws
        ws.resume()
        bidMap = [:]; askMap = [:]

        do {
            for message in subscriptions { try await ws.send(.string(message)) }
        } catch {
            return false
        }

        let pinger = Task { [source] in
            let ping = source == "bitget" ? "ping" : #"{"op":"ping"}"#
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(source == "bitget" ? 25 : 20))
                try? await ws.send(.string(ping))
            }
        }
        let painter = Task {
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(250))
                publish()
            }
        }
        defer {
            pinger.cancel()
            painter.cancel()
            ws.cancel(with: .goingAway, reason: nil)
        }

        while !Task.isCancelled {
            guard let message = try? await ws.receive() else { break }
            isLive = true
            if case .string(let text) = message { handle(text) }
        }
        return isLive
    }

    private var subscriptions: [String] {
        if source == "bitget" {
            return ["books", "ticker", "candle" + (Self.bitgetTF[timeframe] ?? "15m")].map { channel in
                #"{"op":"subscribe","args":[{"instType":"USDT-FUTURES","channel":"\#(channel)","instId":"\#(symbol)"}]}"#
            }
        }
        return [#"{"op":"subscribe","args":["orderbook.\#(Self.depth).\#(symbol)","tickers.\#(symbol)","kline.\#(timeframe).\#(symbol)"]}"#]
    }

    private static let bitgetTF = ["1": "1m", "3": "3m", "5": "5m", "15": "15m", "30": "30m",
                                   "60": "1H", "120": "2H", "240": "4H", "D": "1D"]

    // MARK: - Разбор сообщений

    /// Не private — тесты подают сообщения напрямую.
    func handle(_ text: String) {
        guard text.first == "{", let data = text.data(using: .utf8),
              let m = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }   // "pong"
        if source == "bitget" { handleBitget(m) } else { handleBybit(m) }
    }

    private func handleBybit(_ m: [String: Any]) {
        guard let topic = m["topic"] as? String else { return }
        if topic.hasPrefix("kline."), let rows = m["data"] as? [[String: Any]], let k = rows.last {
            setBar(time: Self.number(k["start"]).map { Int($0 / 1000) }, k["open"], k["high"], k["low"], k["close"],
                   volume: k["volume"])
            return
        }
        guard let d = m["data"] as? [String: Any] else { return }
        if topic.hasPrefix("orderbook.") {
            applyBook(snapshot: m["type"] as? String == "snapshot", bids: d["b"], asks: d["a"])
        } else if topic.hasPrefix("tickers.") {
            // в изменениях (delta) присылают только поменявшиеся поля
            setPrice(Self.number(d["lastPrice"]), change: Self.number(d["price24hPcnt"]))
        }
    }

    private func handleBitget(_ m: [String: Any]) {
        guard let arg = m["arg"] as? [String: Any], let channel = arg["channel"] as? String else { return }
        if channel.hasPrefix("candle") {
            // свечи — массивы строк [время мс, open, high, low, close, …]; в снимке их много — берём последнюю
            guard let rows = m["data"] as? [[Any]],
                  let k = rows.max(by: { (Self.number($0.first) ?? 0) < (Self.number($1.first) ?? 0) }), k.count >= 5
            else { return }
            setBar(time: Self.number(k[0]).map { Int($0 / 1000) }, k[1], k[2], k[3], k[4],
                   volume: k.count > 5 ? k[5] : nil)   // [5] — объём в монетах
            return
        }
        guard let d = (m["data"] as? [[String: Any]])?.first else { return }
        if channel == "books" {
            applyBook(snapshot: m["action"] as? String == "snapshot", bids: d["bids"], asks: d["asks"])
        } else if channel == "ticker" {
            setPrice(Self.number(d["lastPr"]), change: Self.number(d["change24h"]))
        }
    }

    private func applyBook(snapshot: Bool, bids: Any?, asks: Any?) {
        if snapshot { bidMap = [:]; askMap = [:] }
        Self.apply(&bidMap, bids)
        Self.apply(&askMap, asks)
        dirty = true
    }

    /// Строки ["цена","объём"]: объём 0 — уровень ушёл. Ключ — число: у Bitget «60.25» и «60.250» — одна цена.
    private static func apply(_ side: inout [Double: Double], _ rows: Any?) {
        guard let rows = rows as? [[Any]] else { return }
        for row in rows where row.count >= 2 {
            guard let price = number(row[0]), let size = number(row[1]) else { continue }
            if size == 0 { side[price] = nil } else { side[price] = size }
        }
    }

    private func setPrice(_ price: Double?, change: Double?) {
        if let price {
            if let last, price != last { direction = price > last ? 1 : -1 }
            last = price
        }
        if let change { changePercent = change * 100 }
    }

    private func setBar(time: Int?, _ open: Any?, _ high: Any?, _ low: Any?, _ close: Any?, volume: Any? = nil) {
        guard let time, let o = Self.number(open), let h = Self.number(high),
              let l = Self.number(low), let c = Self.number(close) else { return }
        pendingBar = Bar(time: time, open: o, high: h, low: l, close: c, volume: Self.number(volume))
    }

    func publish() {
        if pendingBar != bar { bar = pendingBar }
        guard dirty else { return }
        dirty = false
        bids = bidMap.sorted { $0.key > $1.key }.prefix(Self.depth).map { Level(price: $0.key, size: $0.value) }
        asks = askMap.sorted { $0.key < $1.key }.prefix(Self.depth).map { Level(price: $0.key, size: $0.value) }
    }

    private static func number(_ v: Any?) -> Double? {
        if let s = v as? String { return Double(s) }
        return (v as? NSNumber)?.doubleValue
    }
}

// MARK: - Группировка стакана

enum BookGrouping {
    /// Шаги группировки под цену монеты: BTC 46 868 → 1, 10, 100; SOL 187 → 0.01, 0.1, 1.
    static func steps(for price: Double) -> [Double] {
        guard price > 0 else { return [] }
        let base = pow(10, floor(log10(price)) - 4)
        return [base, base * 10, base * 100]
    }

    /// Сложить уровни в корзины по шагу: покупки — вниз, продажи — вверх (как на биржах).
    static func group(_ levels: [MarketFeed.Level], step: Double?, isBid: Bool) -> [MarketFeed.Level] {
        guard let step, step > 0 else { return levels }
        var out: [MarketFeed.Level] = []
        for level in levels {
            let bucket = ((isBid ? floor(level.price / step + 1e-9) : ceil(level.price / step - 1e-9)) * step)
            if let lastBucket = out.last, abs(lastBucket.price - bucket) < step / 2 {
                out[out.count - 1] = .init(price: bucket, size: lastBucket.size + level.size)
            } else {
                out.append(.init(price: bucket, size: level.size))
            }
        }
        return out
    }
}
