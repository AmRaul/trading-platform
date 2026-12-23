import Foundation
import Observation

/// Марк-цены монет открытых позиций — с публичного WebSocket биржи, как в приложении Bybit.
/// Нужны, чтобы PnL позиций и счёта двигался с каждым тиком, а не только когда сервер перечитает счёт
/// (при живом личном потоке это раз в 30 с: события счёта приходят на сделки, а не на движение цены).
///
/// Bybit: `tickers.SYMBOL` → markPrice (в изменениях — только поменявшиеся поля).
/// Bitget: канал `ticker` → markPrice. Экран обновляем не чаще 4 раз в секунду.
@Observable
final class MarkFeed {
    /// Монета → последняя марк-цена из потока. Пусто — потока нет, PnL остаётся серверным.
    private(set) var marks: [String: Double] = [:]

    @ObservationIgnored private var pending: [String: Double] = [:]
    @ObservationIgnored private var dirty = false
    @ObservationIgnored private var symbols: Set<String> = []
    @ObservationIgnored private var source = "bybit"
    @ObservationIgnored private var loop: Task<Void, Never>?

    /// Следить за этими монетами. Тот же набор — ничего не делает; другой — переподключение.
    func watch(_ symbols: Set<String>, source: String) {
        if symbols == self.symbols && source == self.source && (loop != nil || symbols.isEmpty) { return }
        stop()
        self.symbols = symbols
        self.source = source
        guard !symbols.isEmpty else { return }
        loop = Task { await run() }
    }

    func stop() {
        loop?.cancel()
        loop = nil
        symbols = []
        pending = [:]
        marks = [:]
    }

    private var urls: [String] {
        source == "bitget"
            ? ["wss://ws.bitget.com/v2/ws/public"]
            : ["wss://stream.bybit.com/v5/public/linear", "wss://stream.bytick.com/v5/public/linear"]
    }

    private func run() async {
        var urlIndex = 0
        while !Task.isCancelled {
            if !(await connect(urls[urlIndex])) { urlIndex = (urlIndex + 1) % urls.count }
            if Task.isCancelled { break }
            try? await Task.sleep(for: .seconds(2))
        }
    }

    private func connect(_ address: String) async -> Bool {
        guard let url = URL(string: address) else { return false }
        let ws = URLSession.shared.webSocketTask(with: url)
        ws.resume()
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
        var opened = false
        while !Task.isCancelled {
            guard let message = try? await ws.receive() else { break }
            opened = true
            if case .string(let text) = message { handle(text) }
        }
        return opened
    }

    private var subscriptions: [String] {
        let list = symbols.sorted()
        if source == "bitget" {
            let args = list.map { #"{"instType":"USDT-FUTURES","channel":"ticker","instId":"\#($0)"}"# }
            return [#"{"op":"subscribe","args":[\#(args.joined(separator: ","))]}"#]
        }
        // по 10 тем в одной подписке — лимит Bybit на запрос
        return stride(from: 0, to: list.count, by: 10).map { i in
            let args = list[i..<min(i + 10, list.count)].map { "\"tickers.\($0)\"" }.joined(separator: ",")
            return #"{"op":"subscribe","args":[\#(args)]}"#
        }
    }

    /// Не private — тесты подают сообщения напрямую.
    func handle(_ text: String) {
        guard text.first == "{", let data = text.data(using: .utf8),
              let m = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        if source == "bitget" {
            guard let arg = m["arg"] as? [String: Any], arg["channel"] as? String == "ticker",
                  let d = (m["data"] as? [[String: Any]])?.first,
                  let symbol = (d["instId"] ?? arg["instId"]) as? String, let mark = Self.number(d["markPrice"])
            else { return }
            set(symbol, mark)
        } else {
            guard let topic = m["topic"] as? String, topic.hasPrefix("tickers."),
                  let d = m["data"] as? [String: Any], let mark = Self.number(d["markPrice"]) else { return }
            set(String(topic.dropFirst("tickers.".count)), mark)
        }
    }

    private func set(_ symbol: String, _ mark: Double) {
        guard mark > 0 else { return }
        pending[symbol] = mark
        dirty = true
    }

    func publish() {
        guard dirty else { return }
        dirty = false
        marks = pending
    }

    private static func number(_ v: Any?) -> Double? {
        if let s = v as? String { return Double(s) }
        return (v as? NSNumber)?.doubleValue
    }
}
