import Foundation
import Observation

/// Терминал ручной торговли: выбранный счёт, его баланс, позиции и ордера, действия над ними.
///
/// Обновление: пока экран «Торговля» открыт — `/state` сразу после каждого действия и по сигналу
/// сервера (`account_changed`: личный поток биржи сообщил об изменении счёта). Пока этот поток жив,
/// опрос — запасной, раз в 30 с; нет потока — каждые 3 с. Цена и стакан — WebSocket биржи (`MarketFeed`).
/// Ушли с экрана или свернули приложение — и опрос, и поток останавливаются.
///
/// Доступ: вход в «Торговлю» — через Face ID один раз; свернули приложение или вышли из аккаунта —
/// спросит снова (`lockTrading()`).
@Observable
final class TerminalStore {
    private(set) var state: TerminalState?
    private(set) var error: String?
    /// Идёт действие (закрытие, отмена…) — кнопки блокируются, второй раз не нажать.
    private(set) var isWorking = false
    private(set) var isUnlocked = false
    /// График открыт во весь экран: экран «Торговли» под ним считается скрытым, но поток и опрос нужны.
    var chartFullscreen = false
    /// Личный поток биржи по счёту жив (сообщает `LiveUpdates`) — опрос редкий.
    var streamLive = false
    private var lastStateAt = Date.distantPast

    /// Выбранный счёт: «биржа-id», помним между запусками.
    var accountKey: String? = UserDefaults.standard.string(forKey: "terminalAccount") {
        didSet {
            guard accountKey != oldValue else { return }
            UserDefaults.standard.set(accountKey, forKey: "terminalAccount")
            state = nil
            error = nil
            restTicker = nil   // у Bitget своя цена
            marks.stop()       // марк-цены другого счёта (у Bitget свои) — до нового состояния не нужны
            if pollTask != nil { feed.start(symbol: symbol, source: marketSource, timeframe: timeframe) }
            Task {
                async let price: Void = refreshTicker()
                await refresh()
                await price
            }
        }
    }

    /// Монета формы ордера — тоже помним.
    var symbol: String = UserDefaults.standard.string(forKey: "terminalSymbol") ?? "BTCUSDT" {
        didSet {
            guard symbol != oldValue else { return }
            UserDefaults.standard.set(symbol, forKey: "terminalSymbol")
            restTicker = nil
            if pollTask != nil { feed.start(symbol: symbol, source: marketSource, timeframe: timeframe) }
            Task { await refreshTicker() }
        }
    }

    /// Таймфрейм графика терминала: "1", "5", "15", "60", "240", "D".
    var timeframe: String = UserDefaults.standard.string(forKey: "terminalTimeframe") ?? "15" {
        didSet {
            guard timeframe != oldValue else { return }
            UserDefaults.standard.set(timeframe, forKey: "terminalTimeframe")
            if pollTask != nil { feed.start(symbol: symbol, source: marketSource, timeframe: timeframe) }
        }
    }

    /// Живой рынок монеты: стакан, цена и текущая свеча по WebSocket биржи.
    let feed = MarketFeed()
    /// Марк-цены монет открытых позиций — PnL на экране двигается с каждым тиком
    let marks = MarkFeed()

    /// Состояние счёта для экрана: позиции и PnL — по живой марк-цене, если поток её дал.
    /// Действия (закрыть, стопы) берут позиции отсюда же — размер и стороны в них серверные.
    var liveState: TerminalState? {
        guard var s = state, !marks.marks.isEmpty else { return state }
        var delta = 0.0
        s.positions = s.positions.map { p in
            guard let mark = marks.marks[p.symbol] else { return p }
            let live = p.marked(mark)
            delta += live.unrealized_pnl - p.unrealized_pnl
            return live
        }
        if delta != 0, var b = s.balance {
            b.unrealized_pnl = b.unrealized_pnl.map { $0 + delta }
            b.equity = b.equity.map { $0 + delta }
            s.balance = b
        }
        return s
    }

    /// Следить за марк-ценами монет, по которым есть позиции (только пока идёт опрос).
    private func watchMarks() {
        guard pollTask != nil else { return }
        marks.watch(Set(state?.positions.map(\.symbol) ?? []), source: marketSource)
    }
    /// Запасная цена по REST — пока поток не подключился или оборвался.
    private var restTicker: MarketTicker?

    /// Последняя цена монеты: из потока, если он живой, иначе по REST.
    var ticker: MarketTicker? {
        if feed.isLive, feed.symbol == symbol, let last = feed.last {
            return MarketTicker(symbol: symbol, last: last, changePercent: feed.changePercent)
        }
        return restTicker
    }

    /// Биржа рыночных данных: у счёта Bitget — Bitget, иначе Bybit (Cryptorg торгует на Bybit).
    var marketSource: String { accountKey?.hasPrefix("bitget-") == true ? "bitget" : "bybit" }

    private var pollTask: Task<Void, Never>?
    private var loadTask: Task<Void, Never>?
    private let api = APIClient.shared

    // MARK: - Доступ

    func unlock() async {
        guard !isUnlocked else { return }
        isUnlocked = await AppLock.authenticate(reason: "Вход в торговлю")
    }

    /// Личность только что подтверждена Face ID при разблокировке приложения.
    func grantAccess() { isUnlocked = true }

    func lockTrading() {
        isUnlocked = false
        stopPolling()
    }

    func clear() {
        lockTrading()
        state = nil
        error = nil
    }

    // MARK: - Опрос

    func startPolling() {
        guard pollTask == nil else { return }
        feed.start(symbol: symbol, source: marketSource, timeframe: timeframe)
        pollTask = Task {
            watchMarks()
            while !Task.isCancelled {
                async let price: Void = refreshTicker()
                // изменения счёта приходят сигналом сервера; опрос — запасной путь
                if !streamLive || Date().timeIntervalSince(lastStateAt) >= 30 { await refresh() }
                await price
                try? await Task.sleep(for: .seconds(3))
            }
        }
    }

    func stopPolling() {
        pollTask?.cancel()
        pollTask = nil
        feed.stop()
        marks.stop()
    }

    /// Счёт для запросов: выбранный, если он ещё есть, иначе первый.
    func account(in accounts: [TradingAccount]) -> TradingAccount? {
        accounts.first { $0.id == accountKey } ?? accounts.first
    }

    func refresh() async {
        guard isUnlocked, let path = basePath else { return }
        if let loadTask { return await loadTask.value }   // запрос уже идёт — не шлём второй
        let key = accountKey
        let task = Task {
            do {
                let new: TerminalState = try await api.get("\(path)/state")
                guard key == accountKey else { return }   // пока ждали ответ, переключили счёт
                state = new
                error = nil
                lastStateAt = Date()
                watchMarks()
            } catch {
                guard key == accountKey else { return }
                self.error = DataStore.message(error)
            }
        }
        loadTask = task
        await task.value
        loadTask = nil
    }

    func refreshTicker() async {
        guard isUnlocked, !(feed.isLive && feed.last != nil) else { return }   // поток живой — REST не нужен
        let symbol = self.symbol
        // нет ответа — оставляем прошлую цену: форма покажет её, сервер всё равно сверит со своей
        guard let new = try? await MarketTicker.fetch(symbol: symbol, source: marketSource),
              symbol == self.symbol else { return }
        restTicker = new
    }

    private var basePath: String? {
        guard let accountKey, let dash = accountKey.lastIndex(of: "-") else { return nil }
        let exchange = accountKey[..<dash]
        let id = accountKey[accountKey.index(after: dash)...]
        return "/api/terminal/\(exchange)/\(id)"
    }

    // MARK: - Действия
    // Каждое: блокируем кнопки → запрос → сразу перечитываем счёт. Ошибку возвращаем экрану.

    /// Закрыть позицию: `fraction` — доля (1 = целиком), `price` — nil по рынку, иначе лимитом.
    func close(_ position: TerminalPosition, fraction: Double, price: Double? = nil) async -> String? {
        await perform("positions/close", TerminalBody.Close(symbol: position.symbol, side: position.side,
                                                            fraction: fraction, price: price))
    }

    /// SL/TP позиции: nil — не менять, 0 — снять.
    func setStops(_ position: TerminalPosition, stopLoss: Double?, takeProfit: Double?) async -> String? {
        await perform("positions/stops", TerminalBody.Stops(symbol: position.symbol, side: position.side,
                                                            stop_loss: stopLoss, take_profit: takeProfit))
    }

    /// Новый ордер. Тело собрано заранее, с client_id: повтор после ошибки сети уйдёт с тем же id,
    /// и если первый на самом деле дошёл — биржа второй отклонит, а не откроет позицию дважды.
    func place(_ body: OrderBody) async -> String? {
        await perform("orders", body)
    }

    /// Перенести лимитный ордер на другую цену (Bybit, Bitget).
    func amend(_ order: TerminalOrder, price: Double) async -> String? {
        await perform("orders/\(order.order_id)/amend", TerminalBody.Amend(symbol: order.symbol, price: price))
    }

    // MARK: - История и журнал (по запросу, без опроса)

    func history(days: Int) async throws -> TerminalHistory {
        guard let path = basePath else { throw APIError(message: "Не выбран счёт") }
        return try await api.get("\(path)/history?days=\(days)")
    }

    /// Исполнения по монете с биржи — стрелки на графике: где купили, где продали.
    func fills(symbol: String, days: Int) async throws -> [Fill] {
        guard let path = basePath else { return [] }
        let reply: FillsReply = try await api.get("\(path)/fills?symbol=\(symbol)&days=\(days)")
        return reply.fills
    }

    func journal() async throws -> [JournalEntry] {
        guard let accountKey, let dash = accountKey.lastIndex(of: "-") else { return [] }
        let exchange = accountKey[..<dash], id = accountKey[accountKey.index(after: dash)...]
        return try await api.get("/api/terminal/journal?exchange=\(exchange)&account_id=\(id)&limit=100")
    }

    func cancel(_ order: TerminalOrder) async -> String? {
        await perform("orders/\(order.order_id)/cancel", TerminalBody.Cancel(symbol: order.symbol))
    }

    /// Позицию ведёт бот — закрывает сам бот (та же команда, что «Закрыть позицию» на экране бота):
    /// сделка попадает в историю бота, его состояние не расходится с биржей.
    func closeViaBot(_ botId: Int) async -> String? {
        await send("/api/trading/close", TerminalBody.BotClose(bot_id: botId))
    }

    private func perform(_ action: String, _ body: some Encodable) async -> String? {
        guard let path = basePath else { return "Не выбран счёт" }
        return await send("\(path)/\(action)", body)
    }

    /// Тело кодируем сразу, здесь: в запрос уходят уже готовые байты (Data),
    /// и Swift не нужно проверять, можно ли кодировать тип в другом потоке.
    private func send(_ path: String, _ body: some Encodable) async -> String? {
        let json: Data
        do { json = try JSONEncoder().encode(body) } catch { return error.localizedDescription }
        return await run { try await self.api.post(path, json: json) }
    }

    private func run(_ request: @escaping @MainActor () async throws -> Void) async -> String? {
        guard !isWorking else { return "Предыдущее действие ещё выполняется" }
        isWorking = true
        defer { isWorking = false }
        do {
            try await request()
            await refresh()
            return nil
        } catch {
            await refresh()   // часть могла выполниться — показать, что на бирже на самом деле
            return DataStore.message(error)
        }
    }
}
