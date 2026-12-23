import Foundation

// Терминал ручной торговли: GET /api/terminal/{биржа}/{счёт}/state и действия над позициями и ордерами.
// Поля — как отдают адаптеры бэкенда (bybit_terminal, bitget_terminal, cryptorg_terminal): одинаково для всех бирж.

/// Что умеет биржа счёта. У Cryptorg — только рынок и закрытие целиком.
struct TerminalCaps: Decodable {
    let limit: Bool
    let cancel: Bool
    let amend: Bool
    let partial_close: Bool

    static let none = TerminalCaps(limit: false, cancel: false, amend: false, partial_close: false)
}

struct TerminalState: Decodable {
    let account: Account
    var balance: Balance?
    let balance_error: String?
    var positions: [TerminalPosition]
    let orders: [TerminalOrder]
    let orders_error: String?
    /// Монеты и стороны, которые ведут боты на этом счёте: туда ручной ордер сервер не пустит.
    let bot_managed: [Managed]?

    struct Managed: Decodable {
        let symbol: String
        let side: String
        let bot_id: Int
        let name: String
    }

    func bot(managing symbol: String, side: String) -> Managed? {
        bot_managed?.first { $0.symbol == symbol && $0.side == side }
    }

    struct Account: Decodable {
        let id: Int
        let name: String
        let exchange: String
        let testnet: Bool
    }

    struct Balance: Decodable {
        var equity: Double?          // с нереализованным PnL
        let wallet: Double?
        let available: Double?       // свободно под новые позиции
        var unrealized_pnl: Double?
        let margin: Double?
    }
}

struct TerminalPosition: Decodable, Identifiable {
    let symbol: String
    let side: String                 // LONG / SHORT
    let size: Double                 // в монетах
    let avg_price: Double
    var mark_price: Double
    let value_usdt: Double
    var unrealized_pnl: Double
    let leverage: String?            // биржи отдают строкой: "5"
    let stop_loss: Double?
    let take_profit: Double?
    let opened_at_ms: Int?
    /// Позицию ведёт бот — терминал её не трогает, только «Закрыть через бота».
    let bot: BotRef?

    struct BotRef: Decodable {
        let bot_id: Int
        let name: String
    }

    var id: String { "\(symbol)-\(side)" }
    var isLong: Bool { side == "LONG" }
    var openedAt: Date? { opened_at_ms.map { Date(timeIntervalSince1970: Double($0) / 1000) } }
    /// Та же позиция по живой марк-цене: к PnL биржи прибавляем движение марк-цены с её снимка —
    /// комиссии и прочее, что биржа уже учла, остаются как были.
    func marked(_ mark: Double) -> TerminalPosition {
        var p = self
        p.unrealized_pnl += (mark - mark_price) * size * (isLong ? 1 : -1)
        p.mark_price = mark
        return p
    }

    /// PnL в % от маржи нет смысла считать без плеча биржи — показываем от объёма, как изменение цены.
    var movePercent: Double {
        guard avg_price > 0 else { return 0 }
        let move = (mark_price - avg_price) / avg_price * 100
        return isLong ? move : -move
    }

    enum CodingKeys: String, CodingKey {
        case symbol, side, size, avg_price, mark_price, value_usdt, unrealized_pnl, leverage,
             stop_loss, take_profit, opened_at_ms, bot
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        symbol = try c.decode(String.self, forKey: .symbol)
        side = try c.decode(String.self, forKey: .side)
        size = try c.decode(Double.self, forKey: .size)
        avg_price = try c.decode(Double.self, forKey: .avg_price)
        mark_price = try c.decode(Double.self, forKey: .mark_price)
        value_usdt = try c.decode(Double.self, forKey: .value_usdt)
        unrealized_pnl = try c.decode(Double.self, forKey: .unrealized_pnl)
        // плечо приходит то строкой, то числом — принимаем оба
        if let s = try? c.decode(String.self, forKey: .leverage) { leverage = s }
        else if let n = try? c.decode(Double.self, forKey: .leverage) { leverage = n.formatted() }
        else { leverage = nil }
        stop_loss = try c.decodeIfPresent(Double.self, forKey: .stop_loss)
        take_profit = try c.decodeIfPresent(Double.self, forKey: .take_profit)
        opened_at_ms = try c.decodeIfPresent(Int.self, forKey: .opened_at_ms)
        bot = try c.decodeIfPresent(BotRef.self, forKey: .bot)
    }
}

struct TerminalOrder: Decodable, Identifiable {
    let order_id: String
    let symbol: String
    let side: String                 // Buy / Sell
    let position_side: String?       // LONG / SHORT
    let type: String                 // limit / market
    let price: Double?
    let qty: Double?
    let filled_qty: Double?
    let trigger_price: Double?
    let reduce_only: Bool?
    let kind: String?                // StopLoss / TakeProfit / … — условные ордера позиции
    let created_ms: Int?

    var id: String { order_id }

    /// «Лимит», «Стоп-лосс», «Тейк-профит», «Закрытие» — что это за ордер.
    var title: String {
        // типы условных ордеров одинаковы у адаптеров Bybit и Bitget
        switch kind?.lowercased() {
        case let k? where k.contains("stoploss"): k.hasPrefix("partial") ? "Стоп-лосс (часть)" : "Стоп-лосс"
        case let k? where k.contains("takeprofit"): k.hasPrefix("partial") ? "Тейк-профит (часть)" : "Тейк-профит"
        case "trailingstop": "Трейлинг-стоп"
        case let k? where !k.isEmpty: "Условный · \(kind ?? "")"
        default: (reduce_only ?? false) ? "Закрытие · \(typeTitle)" : typeTitle
        }
    }

    private var typeTitle: String { type == "limit" ? "Лимит" : type == "market" ? "Рынок" : type.capitalized }
}

/// Тела запросов терминала
enum TerminalBody {
    struct Cancel: Encodable { let symbol: String }
    struct Close: Encodable {
        let symbol: String
        let side: String
        let fraction: Double
        let price: Double?           // nil — по рынку, иначе лимитом (reduce-only)
    }
    /// nil — не менять, 0 — снять.
    struct Stops: Encodable {
        let symbol: String
        let side: String
        let stop_loss: Double?
        let take_profit: Double?
    }
    struct BotClose: Encodable { let bot_id: Int }
}

// MARK: - Правила SL/TP (как app/domain/terminal/orders.py на сервере)

enum StopsRule {
    /// Ошибки SL/TP относительно текущей цены. nil — поле не задано.
    /// `refName` — с чем сравниваем: текущая цена, у лимитного ордера — цена ордера.
    static func errors(isLong: Bool, mark: Double, stopLoss: Double?, takeProfit: Double?,
                       refName: String = "текущей цены") -> [String] {
        var out: [String] = []
        if let sl = stopLoss {
            if sl <= 0 { out.append("Стоп должен быть больше нуля") }
            else if isLong && sl >= mark { out.append("Стоп лонга должен быть ниже \(refName)") }
            else if !isLong && sl <= mark { out.append("Стоп шорта должен быть выше \(refName)") }
        }
        if let tp = takeProfit {
            if tp <= 0 { out.append("Тейк должен быть больше нуля") }
            else if isLong && tp <= mark { out.append("Тейк лонга должен быть выше \(refName)") }
            else if !isLong && tp >= mark { out.append("Тейк шорта должен быть ниже \(refName)") }
        }
        return out
    }

    /// Результат, если позиция закроется по цене `price`: размер в монетах × движение. Без комиссий.
    static func pnl(isLong: Bool, size: Double, avg: Double, at price: Double) -> Double {
        size * (price - avg) * (isLong ? 1 : -1)
    }
}

// MARK: - Поле цены

/// Что ввели в поле цены: пусто, не число или цена. Запятая тоже считается (русская клавиатура).
enum PriceInput: Equatable {
    case empty, invalid, price(Double)

    init(_ text: String) {
        let t = text.replacingOccurrences(of: ",", with: ".").filter { !$0.isWhitespace }
        if t.isEmpty { self = .empty; return }
        guard let v = Double(t), v.isFinite, v > 0 else { self = .invalid; return }
        self = .price(v)
    }

    var value: Double? {
        if case .price(let v) = self { return v }
        return nil
    }
}

// MARK: - Новый ордер

/// Форма ордера терминала. Проверки — как `validate_order` на сервере (app/domain/terminal/orders.py),
/// чтобы ошибку видно было до отправки. Сервер всё равно проверяет ещё раз.
///
/// Сумма — номинал позиции в USDT (как на сервере): маржа = сумма / плечо.
struct OrderDraft {
    var isLong = true
    var isLimit = false
    var amount: Double = 0
    var leverage = 5
    var priceText = ""
    var withStops = false
    var slText = ""
    var tpText = ""

    static let maxLeverage = 20           // MAX_LEVERAGE на сервере
    static let maxLimitDistance = 0.5     // лимит дальше 50% от рынка — почти наверняка опечатка

    var side: String { isLong ? "LONG" : "SHORT" }
    var limitPrice: PriceInput { PriceInput(priceText) }
    var stopLoss: PriceInput { withStops ? PriceInput(slText) : .empty }
    var takeProfit: PriceInput { withStops ? PriceInput(tpText) : .empty }

    /// Цена, по которой считаем количество и SL/TP: у лимита — цена ордера, у рыночного — последняя.
    func entryPrice(last: Double?) -> Double? {
        isLimit ? limitPrice.value : last
    }

    var margin: Double { amount / Double(max(leverage, 1)) }

    func quantity(last: Double?) -> Double? {
        guard let p = entryPrice(last: last), p > 0, amount > 0 else { return nil }
        return amount / p
    }

    /// Результат на стопе / тейке: номинал × движение цены от входа. Без комиссий.
    func result(at price: Double?, last: Double?) -> Double? {
        guard let price, let entry = entryPrice(last: last), entry > 0 else { return nil }
        return amount * (price - entry) / entry * (isLong ? 1 : -1)
    }

    /// Ошибки — ордер не отправить.
    func problems(last: Double?) -> [String] {
        var out: [String] = []
        if amount <= 0 { out.append("Укажите сумму") }
        if !(1...Self.maxLeverage).contains(leverage) { out.append("Плечо от 1 до \(Self.maxLeverage)") }
        guard let last, last > 0 else { return out + ["Нет цены монеты — подождите"] }
        var ref = last
        var refName = "текущей цены"
        if isLimit {
            guard let price = limitPrice.value else { return out + ["Укажите цену лимитного ордера"] }
            if abs(price - last) / last > Self.maxLimitDistance {
                out.append("Цена дальше 50% от рынка — проверьте цену")
            }
            ref = price
            refName = "цены ордера"
        }
        if stopLoss == .invalid { out.append("Стоп: нужно число больше нуля") }
        if takeProfit == .invalid { out.append("Тейк: нужно число больше нуля") }
        out += StopsRule.errors(isLong: isLong, mark: ref, stopLoss: stopLoss.value, takeProfit: takeProfit.value,
                                refName: refName)
        return out
    }

    /// Предупреждения — отправить можно, но стоит посмотреть.
    func warnings(available: Double?) -> [String] {
        var out: [String] = []
        if let available, margin > available {
            out.append("Маржа \(Self.money(margin)) больше доступного \(Self.money(available)) — биржа может отклонить")
        }
        if withStops && stopLoss == .empty { out.append("Без стоп-лосса") }
        return out
    }

    /// Сумма по доле доступного: доступно × плечо × доля, вниз до цента.
    static func amount(percent: Double, available: Double, leverage: Int) -> Double {
        (available * Double(leverage) * percent * 100).rounded(.down) / 100
    }

    func body(symbol: String, clientId: String) -> OrderBody {
        OrderBody(symbol: symbol, side: side, order_type: isLimit ? "limit" : "market",
                  amount_usdt: (amount * 100).rounded(.down) / 100, leverage: leverage,
                  price: isLimit ? limitPrice.value : nil,
                  stop_loss: stopLoss.value, take_profit: takeProfit.value, client_id: clientId)
    }

    private static func money(_ v: Double) -> String { String(format: "%.2f $", v) }
}

/// POST /api/terminal/{биржа}/{счёт}/orders. client_id — защита от двойной отправки:
/// повтор с тем же id биржа отклонит.
struct OrderBody: Encodable, Equatable {
    let symbol: String
    let side: String
    let order_type: String
    let amount_usdt: Double
    let leverage: Int
    let price: Double?
    let stop_loss: Double?
    let take_profit: Double?
    let client_id: String
}

// MARK: - История, журнал, скринер

/// GET /api/terminal/{биржа}/{счёт}/history?days= — закрытые сделки счёта с биржи (и ручные, и ботов).
struct TerminalHistory: Decodable {
    let days: Int
    let closed: [ClosedTrade]
    let total_pnl: Double
    let wins: Int
    let count: Int

    struct ClosedTrade: Decodable, Identifiable {
        let symbol: String
        let side: String
        let qty: Double
        let entry_price: Double
        let exit_price: Double
        let value_usdt: Double
        let pnl: Double
        let closed_at_ms: Int

        var id: String { "\(symbol)-\(side)-\(closed_at_ms)-\(qty)" }
        var closedAt: Date { Date(timeIntervalSince1970: Double(closed_at_ms) / 1000) }
    }
}

/// GET /api/terminal/{exchange}/{id}/fills — исполнение с биржи (и ручное, и бота).
/// side — buy / sell; action — open / close, nil — биржа не сказала (Bitget в одностороннем режиме).
struct Fill: Codable, Equatable {
    let time_ms: Int
    let price: Double
    let qty: Double
    let side: String
    let action: String?
}

struct FillsReply: Decodable {
    let fills: [Fill]
}

/// GET /api/terminal/journal — что делали в терминале: каждое действие, удачное или нет.
struct JournalEntry: Decodable, Identifiable {
    let id: Int
    let time: String?
    let action: String           // place / cancel / amend / stops / close
    let symbol: String?
    let side: String?
    let order_type: String?
    let amount_usdt: Double?
    let price: Double?
    let leverage: Int?
    let stop_loss: Double?
    let take_profit: Double?
    let fraction: Double?
    let success: Bool
    let error: String?

    var date: Date? {
        guard let time else { return nil }
        // сервер отдаёт isoformat: с долями секунды или без, иногда без пояса (UTC)
        let withZone = time.contains("+") || time.hasSuffix("Z") ? time : time + "Z"
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = f.date(from: withZone) { return d }
        f.formatOptions = [.withInternetDateTime]
        return f.date(from: withZone)
    }

    /// «Открыт рынком на 100 $ ×5», «Закрыта 50% лимитом», «SL/TP», «Отмена ордера»…
    var title: String {
        switch action {
        case "place":
            let type = order_type == "limit" ? "лимит" : "рынок"
            let amount = amount_usdt.map { " · \(Self.money($0))" } ?? ""
            let lev = leverage.map { " ×\($0)" } ?? ""
            return "Ордер \(type)\(amount)\(lev)"
        case "close":
            let part = fraction.map { $0 >= 1 ? "целиком" : "\(Int(($0 * 100).rounded()))%" } ?? ""
            return "Закрытие \(part)\(order_type == "limit" ? " лимитом" : "")"
        case "stops": return "TP / SL"
        case "cancel": return "Отмена ордера"
        case "amend": return "Перенос ордера"
        default: return action
        }
    }

    private static func money(_ v: Double) -> String { String(format: "%.2f $", v) }
}

/// GET /api/terminal/screener — волатильные монеты топ-50 Bybit по обороту (кэш сервера 60 с).
struct ScreenerReply: Decodable {
    let rows: [Row]
    let scanned_at_ms: Int?
    let stale: Bool?
    let error: String?

    struct Row: Decodable, Identifiable {
        let symbol: String
        let last_price: Double?
        let avg_candle_pct: Double?
        let change_24h_pct: Double?
        let range_pct: Double?
        let vol_1h_pct: Double?
        let turnover_24h: Double?
        let funding_rate: Double?
        let regime: String?

        var id: String { symbol }
    }

    /// Режим монеты по объёму часа и месту в дневном диапазоне (app/domain/screener.py).
    static func regimeTitle(_ regime: String?) -> String? {
        switch regime {
        case "PUMPING": "памп"
        case "DUMPING": "слив"
        case "TURNING": "разворот"
        case "COOLING": "остывает"
        default: nil
        }
    }

    static func regimeHint(_ regime: String?) -> String? {
        switch regime {
        case "PUMPING": "объём часа ≥15% дня, цена у хая дня — лонг вдогонку опасен"
        case "DUMPING": "объём часа ≥15% дня, цена у лоя дня — смотреть шорт"
        case "TURNING": "объём часа ≥15% дня, цена в середине диапазона — ждать направления"
        case "COOLING": "объём часа <5% дня — интерес ушёл"
        default: nil
        }
    }
}

extension TerminalBody {
    struct Amend: Encodable {
        let symbol: String
        let price: Double
    }
}
