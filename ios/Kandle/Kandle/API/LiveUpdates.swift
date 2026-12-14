import Foundation
import Observation

/// Живые данные с сервера по WebSocket (тот же канал, что у сайта: wss://kandle.tech/api/ws).
///
/// Что приходит:
/// - `price_update` — цена монеты, на которую подписались (для живого PnL открытых позиций);
/// - события ботов: вход, добор, сдвиг стопа трейлингом, закрытие — по ним экраны перечитывают данные.
///
/// Протокол: подключились → первым сообщением {"type":"auth","token":…} → сервер отвечает "authenticated"
/// → шлём {"type":"subscribe_price","symbol":…}. Токен не в адресе: адреса пишутся в логи nginx.
@Observable
final class LiveUpdates {
    enum Status { case offline, connecting, online }

    private(set) var status: Status = .offline
    /// Последние цены по монетам. Обновляются не чаще раза в секунду, чтобы не дёргать экран на каждый тик.
    private(set) var prices: [String: Double] = [:]
    /// Растёт на каждое событие бота — экраны следят за ним через `.onChange` и перечитывают данные.
    private(set) var botsVersion = 0

    private let url = URL(string: "wss://kandle.tech/api/ws")!
    private var task: URLSessionWebSocketTask?
    private var loop: Task<Void, Never>?
    private var symbols: Set<String> = []
    private var pendingPrices: [String: Double] = [:]
    private var flushScheduled = false

    // MARK: - Управление подключением

    /// Подключиться и держать соединение (переподключаясь), пока не вызван `stop()`.
    func start() {
        guard loop == nil else { return }
        loop = Task { await runLoop() }
    }

    func stop() {
        loop?.cancel()
        loop = nil
        task?.cancel(with: .goingAway, reason: nil)
        task = nil
        status = .offline
    }

    /// Нужны цены этих монет. Подписки копятся и повторяются после переподключения.
    func watch(_ newSymbols: some Sequence<String>) {
        for symbol in newSymbols where !symbols.contains(symbol) {
            symbols.insert(symbol)
            if status == .online { send(["type": "subscribe_price", "symbol": symbol]) }
        }
    }

    // MARK: - Живой PnL

    /// PnL открытой позиции по последней цене; нет цены — то, что прислал сервер.
    /// total_size — объём в USDT, поэтому PnL = объём × изменение цены в % (как position_calculator.py).
    func unrealizedPnl(of bot: Bot) -> Double? {
        guard let position = bot.open_position else { return nil }
        guard let price = prices[bot.symbol], let avg = position.average_price, avg > 0 else {
            return position.unrealized_pnl
        }
        let move = (price - avg) / avg
        return position.total_size * (bot.side == "SHORT" ? -move : move)
    }

    // MARK: - Внутренности

    private func runLoop() async {
        var delay: UInt64 = 1
        while !Task.isCancelled {
            let authenticated = await connectOnce()
            if Task.isCancelled { break }
            status = .offline
            // не пустили — скорее всего, истёк токен: обновим перед следующей попыткой
            if !authenticated { _ = await APIClient.shared.refresh() }
            delay = authenticated ? 1 : min(delay * 2, 30)   // при ошибках ждём дольше: 2, 4, 8… до 30 с
            try? await Task.sleep(nanoseconds: delay * 1_000_000_000)
        }
    }

    /// Одно подключение: живёт, пока сокет не закроется. Возвращает, успели ли авторизоваться.
    private func connectOnce() async -> Bool {
        guard let token = await APIClient.shared.validAccessToken() else { return false }
        status = .connecting
        let task = URLSession.shared.webSocketTask(with: url)
        self.task = task
        task.resume()
        send(["type": "auth", "token": token])

        var authenticated = false
        let pinger = Task {
            // сервер и прокси рвут молчащие соединения — раз в 25 с напоминаем о себе
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 25_000_000_000)
                send(["type": "ping"])
            }
        }
        defer { pinger.cancel() }

        while !Task.isCancelled {
            guard let message = try? await task.receive() else { break }
            guard case .string(let text) = message,
                  let json = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any],
                  let type = json["type"] as? String else { continue }

            switch type {
            case "authenticated":
                authenticated = true
                status = .online
                for symbol in symbols { send(["type": "subscribe_price", "symbol": symbol]) }
                botsVersion += 1   // пока были офлайн, могло что-то случиться — перечитать
            case "price_update":
                if let symbol = json["symbol"] as? String, let price = json["price"] as? Double {
                    bufferPrice(symbol, price)
                }
            case "position_opened", "pyramiding_order_added", "trailing_stop_moved",
                 "position_closed", "stop_loss_triggered", "straddle_finished":
                #if DEBUG
                print("[WS] \(type) bot \(json["bot_id"] ?? "?")")
                #endif
                botsVersion += 1
            default:
                break   // pong, subscribed — нам не нужны
            }
        }
        return authenticated
    }

    private func bufferPrice(_ symbol: String, _ price: Double) {
        pendingPrices[symbol] = price
        guard !flushScheduled else { return }
        flushScheduled = true
        Task {
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            prices.merge(pendingPrices) { _, new in new }
            pendingPrices = [:]
            flushScheduled = false
        }
    }

    private func send(_ payload: [String: Any]) {
        guard let task, let data = try? JSONSerialization.data(withJSONObject: payload),
              let text = String(data: data, encoding: .utf8) else { return }
        task.send(.string(text)) { _ in }
    }
}
