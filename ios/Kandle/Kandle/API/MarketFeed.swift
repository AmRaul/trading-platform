import Foundation
import Observation

/// Живой рынок одной монеты напрямую с публичного WebSocket биржи: стакан и последняя цена.
/// Без ключей и без нашего сервера — как сайт (frontend/app/terminal/marketFeeds.ts).
///
/// Протокол:
/// - Bybit: `orderbook.200.SYMBOL` (снимок, потом изменения) и `tickers.SYMBOL` (цена, изменение за сутки);
/// - Bitget: каналы `books` и `ticker`, ответ на ping — строка "pong".
///
/// Стакан меняется каждые 20–100 мс — экран перерисовываем не чаще 4 раз в секунду.
/// Обрыв — переподключение через 2 с (у Bybit — по запасному адресу); после него приходит новый снимок.
@Observable
final class MarketFeed {
    struct Level: Equatable { let price: Double; let size: Double }

    private(set) var bids: [Level] = []      // по убыванию цены
    private(set) var asks: [Level] = []      // по возрастанию цены
    private(set) var last: Double?
    private(set) var changePercent: Double?
    private(set) var isLive = false
    /// Цена выросла (+1) / упала (−1) с прошлого тика — для цвета.
    private(set) var direction = 0
    private(set) var symbol = ""
    private(set) var source = "bybit"

    /// Уровней на сторону: 200 — чтобы при группировке по 10–100 шагов осталось что показать
    /// (у BTC 50 уровней по 0.1 $ — это всего 5 $ цены).
    static let depth = 200

    @ObservationIgnored private var bidMap: [Double: Double] = [:]
    @ObservationIgnored private var askMap: [Double: Double] = [:]
    @ObservationIgnored private var dirty = false
    @ObservationIgnored private var loop: Task<Void, Never>?
    @ObservationIgnored private var socket: URLSessionWebSocketTask?

    // MARK: - Управление

    /// Подключиться к монете (или переключиться). Повторный вызов с той же монетой ничего не делает.
    func start(symbol: String, source: String) {
        if loop != nil && symbol == self.symbol && source == self.source { return }
        stop()
        self.symbol = symbol
        self.source = source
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
            return ["books", "ticker"].map { channel in
                #"{"op":"subscribe","args":[{"instType":"USDT-FUTURES","channel":"\#(channel)","instId":"\#(symbol)"}]}"#
            }
        }
        return [#"{"op":"subscribe","args":["orderbook.\#(Self.depth).\#(symbol)","tickers.\#(symbol)"]}"#]
    }

    // MARK: - Разбор сообщений

    /// Не private — тесты подают сообщения напрямую.
    func handle(_ text: String) {
        guard text.first == "{", let data = text.data(using: .utf8),
              let m = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }   // "pong"
        if source == "bitget" { handleBitget(m) } else { handleBybit(m) }
    }

    private func handleBybit(_ m: [String: Any]) {
        guard let topic = m["topic"] as? String, let d = m["data"] as? [String: Any] else { return }
        if topic.hasPrefix("orderbook.") {
            applyBook(snapshot: m["type"] as? String == "snapshot", bids: d["b"], asks: d["a"])
        } else if topic.hasPrefix("tickers.") {
            // в изменениях (delta) присылают только поменявшиеся поля
            setPrice(Self.number(d["lastPrice"]), change: Self.number(d["price24hPcnt"]))
        }
    }

    private func handleBitget(_ m: [String: Any]) {
        guard let arg = m["arg"] as? [String: Any], let channel = arg["channel"] as? String,
              let d = (m["data"] as? [[String: Any]])?.first else { return }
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

    func publish() {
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
