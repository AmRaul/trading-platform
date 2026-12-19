import Foundation
import Observation

/// Живые данные с сервера по WebSocket (тот же канал, что у сайта: wss://kandle.tech/api/ws).
///
/// Что приходит:
/// - `price_update` — цена монеты, на которую подписались (для живого PnL открытых позиций);
/// - события ботов: вход, добор, сдвиг стопа трейлингом, закрытие — по ним экраны перечитывают данные;
/// - `account_changed` — на счёте, открытом в терминале, что-то изменилось (ордер, сделка, позиция,
///   баланс): сервер держит личный поток биржи, терминал сразу перечитывает /state.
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
    /// Растёт на каждое изменение счёта терминала — терминал перечитывает /state.
    private(set) var accountVersion = 0
    /// Личный поток биржи по счёту терминала жив — опрос /state можно делать редко.
    private(set) var accountLive = false

    private let url = URL(string: "wss://kandle.tech/api/ws")!
    private var task: URLSessionWebSocketTask?
    private var loop: Task<Void, Never>?
    private var symbols: Set<String> = []
    /// Счёт, открытый в терминале: биржа и id. Повторяем после переподключения.
    private var watchedAccount: (exchange: String, id: Int)?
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
        accountLive = false
    }

    /// Нужны цены этих монет. Подписки копятся и повторяются после переподключения.
    func watch(_ newSymbols: some Sequence<String>) {
        for symbol in newSymbols where !symbols.contains(symbol) {
            symbols.insert(symbol)
            if status == .online { send(["type": "subscribe_price", "symbol": symbol]) }
        }
    }

    /// Терминал открыл счёт ("bybit-3"); nil — закрыл.
    func watchAccount(_ key: String?) {
        if let old = watchedAccount {
            if status == .online { send(["type": "unwatch_account", "exchange": old.exchange, "account_id": old.id]) }
        }
        accountLive = false
        watchedAccount = nil
        guard let key, let dash = key.lastIndex(of: "-"), let id = Int(key[key.index(after: dash)...]) else { return }
        watchedAccount = (String(key[..<dash]), id)
        sendWatch()
    }

    private func sendWatch() {
        guard status == .online, let a = watchedAccount else { return }
        send(["type": "watch_account", "exchange": a.exchange, "account_id": a.id])
    }

    private func isWatched(_ json: [String: Any]) -> Bool {
        guard let a = watchedAccount else { return false }
        return json["exchange"] as? String == a.exchange && json["account_id"] as? Int == a.id
    }

    // MARK: - Живой PnL

    /// PnL открытой позиции по последней цене; нет цены — то, что прислал сервер.
    /// total_size — объём в USDT, поэтому PnL = объём × изменение цены в % (как position_calculator.py).
    func unrealizedPnl(of bot: Bot) -> Double? {
        if let legs = bot.basket?.legs, !legs.isEmpty {
            return legs.map { legPnl($0) ?? 0 }.reduce(0, +)
        }
        guard let position = bot.open_position else { return nil }
        guard let price = prices[bot.symbol], let avg = position.average_price, avg > 0 else {
            return position.unrealized_pnl
        }
        let move = (price - avg) / avg
        return position.total_size * (bot.side == "SHORT" ? -move : move)
    }

    /// PnL монеты корзины по живой цене; нет цены — то, что прислал сервер.
    func legPnl(_ leg: BasketLeg) -> Double? {
        guard let price = prices[leg.symbol], leg.entry_price > 0 else { return leg.unrealized_pnl }
        let move = (price - leg.entry_price) / leg.entry_price
        return leg.size_usdt * (leg.side == "SHORT" ? -move : move)
    }

    // MARK: - Внутренности

    private func runLoop() async {
        var delay: UInt64 = 1
        while !Task.isCancelled {
            let authenticated = await connectOnce()
            if Task.isCancelled { break }
            status = .offline
            accountLive = false   // без нашего сокета событий счёта не будет — терминал опрашивает чаще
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
                sendWatch()
                botsVersion += 1   // пока были офлайн, могло что-то случиться — перечитать
            case "account_changed":
                if isWatched(json) { accountVersion += 1 }
            case "account_stream":
                if isWatched(json) { accountLive = json["live"] as? Bool ?? false }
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
