import Foundation

/// Бот, как его отдаёт GET /api/bots/, но с настройками целиком (сырой JSON) — для шаблонов.
struct TemplateBot: Decodable, Identifiable {
    let id: Int
    let name: String
    let symbol: String
    let side: String
    let exchange: String
    let config: [String: JSONValue]
    let account_id: Int?
    let bybit_account_id: Int?
    let exchange_account_id: Int?
    let forward_test: String?

    /// «Шорт альтов · SOLUSDT» → «Шорт альтов» (как группы на экране ботов).
    var strategy: String {
        let suffix = " · \(symbol)"
        return name.hasSuffix(suffix) ? String(name.dropLast(suffix.count)) : name
    }
}

/// Монета из списка биржи (GET /api/terminal/symbols).
struct MarketSymbol: Decodable, Identifiable, Hashable {
    let symbol: String
    let base: String
    let last_price: Double?
    let change_24h_pct: Double?
    let turnover_24h: Double?
    var id: String { symbol }
}

/// Черновик нового бота: всё, что меняется в форме, плюс исходные настройки шаблона.
///
/// Как собираются настройки для сервера: берём настройки шаблона целиком (`baseConfig`) и поверх
/// записываем поля формы. Так новый бот — точная копия шаблона, кроме того, что поменяли руками,
/// даже если на сервере появятся поля, о которых приложение не знает.
struct BotDraft {
    enum BotType: String, CaseIterable, Identifiable {
        case pyramiding, dca, straddle
        var id: String { rawValue }
        var title: String { switch self { case .pyramiding: "Пирамидинг"; case .dca: "DCA"; case .straddle: "Straddle" } }
        var hint: String {
            switch self {
            case .pyramiding: "Добирает ордера, когда цена идёт в нашу сторону."
            case .dca: "Усредняет: страховочные ордера ниже рынка (для шорта — выше)."
            case .straddle: "При запуске открывает LONG и SHORT. Рабочая сторона добирает, вторая страхует."
            }
        }
    }

    enum Exchange: String, CaseIterable, Identifiable {
        case cryptorg, bybit, bitget, paper
        var id: String { rawValue }
        var title: String { self == .paper ? "Бумага" : rawValue.capitalized }
        var isReal: Bool { self != .paper }
    }

    enum SignalType: String, CaseIterable, Identifiable {
        case mrc, supertrend, donchian
        var id: String { rawValue }
        var title: String { switch self { case .mrc: "MRC"; case .supertrend: "Supertrend"; case .donchian: "Donchian" } }
    }

    // MARK: Основное
    var templateName: String?            // nil — с нуля
    var strategy = ""                    // имя стратегии без монеты: «Шорт альтов · 15m»
    var name = ""
    var nameEdited = false               // имя меняли руками — больше не подставляем автоматически
    var symbol = ""
    var side = "LONG"
    var exchange: Exchange = .paper
    var accountId: Int?                  // счёт выбранной биржи (для бумаги не нужен)

    // MARK: Объём и сетка
    var botType: BotType = .pyramiding
    var entrySize = 10.0
    var leverage = 10
    var orderCount = 4
    var stepPercent = 4.0
    var pyramidingMultiplier = 1.5
    var dcaMultiplier = 1.0
    var dcaMultiplierPrice = 1.0

    // MARK: Выход
    var slEnabled = true
    var slInitial = 5.0
    var tpPercent = 3.0
    var useTrailing = true
    var trailingPercent = 1.5
    /// С какого ордера трейлинг; 0 — авто (со 2-го при безубытке, иначе с 3-го)
    var trailingFromOrder = 0
    var slBreakevenOnOrder2 = true
    var slBreakevenPlus = 0.5
    var slAfterOrder3 = 2.0
    var cycle = false

    // MARK: Straddle
    var phase2AfterSteps = 3
    var addStopSteps = 1.0
    var timeStopEnabled = true
    var timeStopMinutes = 240
    var maxRearms = 1

    // MARK: Вход по сигналу
    var signalEnabled = false
    var signalType: SignalType = .mrc
    var timeframe = "15"
    var entryBand = 2
    var stPeriod = 10
    var stMult = 3.0
    var trendEnabled = true
    var trendPeriod = 200
    var trendFastEnabled = false
    var trendFast = 50
    var trendTimeframe = "D"
    var donchianEntryDays = 20
    var donchianExitMode = "channel"     // channel / ema
    var donchianExitDays = 10
    var exitEmaPeriod = 20
    var atrStopEnabled = false
    var atrStopMult = 1.5
    var atrPeriod = 14
    var riskPerTrade = 10.0

    // исходные настройки шаблона — всё, чего нет в форме, уходит отсюда как было
    private var baseConfig: [String: JSONValue] = [:]
    private var baseSignal: [String: JSONValue] = [:]

    static let signalTimeframes = ["1", "3", "5", "15", "30", "60", "120", "240"]
    static let trendTimeframes = ["60", "240", "D"]

    init() {}

    /// Копия бота-шаблона; монету выбирают заново.
    init(template bot: TemplateBot) {
        templateName = bot.strategy
        strategy = bot.strategy
        side = bot.side
        exchange = Exchange(rawValue: bot.exchange) ?? .paper
        accountId = switch exchange {
        case .cryptorg: bot.account_id
        case .bybit: bot.bybit_account_id
        case .bitget: bot.exchange_account_id
        case .paper: nil
        }

        let c = bot.config
        baseConfig = c
        botType = BotType(rawValue: c["bot_type"]?.string ?? "") ?? .pyramiding
        entrySize = c["entry_size_usdt"]?.double ?? entrySize
        leverage = c["leverage"]?.int ?? leverage
        orderCount = c["order_count"]?.int ?? orderCount
        stepPercent = c["step_percent"]?.double ?? stepPercent
        pyramidingMultiplier = c["pyramiding_multiplier"]?.double ?? pyramidingMultiplier
        dcaMultiplier = c["dca_multiplier"]?.double ?? dcaMultiplier
        dcaMultiplierPrice = c["dca_multiplier_price"]?.double ?? dcaMultiplierPrice
        if let sl = c["sl_initial"] {
            slEnabled = !sl.isNull
            slInitial = sl.double ?? slInitial
        }
        tpPercent = c["tp_percent"]?.double ?? tpPercent
        useTrailing = c["use_trailing"]?.bool ?? useTrailing
        trailingPercent = c["trailing_percent"]?.double ?? trailingPercent
        trailingFromOrder = c["trailing_from_order"]?.int ?? 0
        slBreakevenOnOrder2 = c["sl_breakeven_on_order2"]?.bool ?? slBreakevenOnOrder2
        slBreakevenPlus = c["sl_breakeven_plus"]?.double ?? slBreakevenPlus
        slAfterOrder3 = c["sl_after_order3"]?.double ?? slAfterOrder3
        cycle = c["cycle"]?.bool ?? cycle
        phase2AfterSteps = c["phase2_after_steps"]?.int ?? phase2AfterSteps
        addStopSteps = c["add_stop_steps"]?.double ?? addStopSteps
        if let t = c["time_stop_minutes"] {
            timeStopEnabled = !t.isNull
            timeStopMinutes = t.int ?? timeStopMinutes
        }
        maxRearms = c["max_rearms"]?.int ?? maxRearms

        if let s = c["entry_signal"]?.object {
            signalEnabled = true
            baseSignal = s
            signalType = SignalType(rawValue: s["type"]?.string ?? "") ?? .mrc
            timeframe = s["timeframe"]?.string ?? timeframe
            entryBand = s["entry_band"]?.int ?? entryBand
            stPeriod = s["st_period"]?.int ?? stPeriod
            stMult = s["st_mult"]?.double ?? stMult
            if let t = s["trend_ema_period"] {
                trendEnabled = !t.isNull
                trendPeriod = t.int ?? trendPeriod
            }
            if let f = s["trend_ema_fast"], let v = f.int {
                trendFastEnabled = true
                trendFast = v
            }
            trendTimeframe = s["trend_timeframe"]?.string ?? trendTimeframe
            donchianEntryDays = s["donchian_entry_days"]?.int ?? donchianEntryDays
            donchianExitMode = s["donchian_exit_mode"]?.string ?? donchianExitMode
            donchianExitDays = s["donchian_exit_days"]?.int ?? donchianExitDays
            exitEmaPeriod = s["exit_ema_period"]?.int ?? exitEmaPeriod
            if let a = s["atr_stop_mult"], let v = a.double {
                atrStopEnabled = true
                atrStopMult = v
            }
            atrPeriod = s["atr_period"]?.int ?? atrPeriod
            riskPerTrade = s["risk_per_trade_usdt"]?.double ?? riskPerTrade
        }
    }

    // MARK: - Имя

    /// Имя по правилу групп: «стратегия · МОНЕТА». Пока имя не трогали руками — подставляем сами.
    mutating func autoName() {
        guard !nameEdited else { return }
        let base = strategy.trimmingCharacters(in: .whitespaces)
        name = base.isEmpty ? symbol : (symbol.isEmpty ? base : "\(base) · \(symbol)")
    }

    mutating func setType(_ type: BotType) {
        botType = type
        if type == .straddle {
            // как на сайте: у straddle свои разумные значения
            side = "NEUTRAL"; orderCount = 4; stepPercent = 2; pyramidingMultiplier = 1
            useTrailing = true; trailingPercent = 5; tpPercent = 100; signalEnabled = false
        } else if side == "NEUTRAL" {
            side = "LONG"
        }
    }

    // MARK: - Для сервера (POST /api/bots/)

    var payload: CreateBotBody {
        var c = baseConfig
        c["bot_type"] = .string(botType.rawValue)
        c["entry_size_usdt"] = .number(entrySize)
        c["leverage"] = .number(Double(leverage))
        c["order_count"] = .number(Double(orderCount))
        c["step_percent"] = .number(stepPercent)
        c["pyramiding_multiplier"] = .number(pyramidingMultiplier)
        c["dca_multiplier"] = .number(dcaMultiplier)
        c["dca_multiplier_price"] = .number(dcaMultiplierPrice)
        c["sl_initial"] = slEnabled ? .number(slInitial) : .null
        c["tp_percent"] = .number(tpPercent)
        c["use_trailing"] = .bool(useTrailing)
        c["trailing_percent"] = .number(trailingPercent)
        c["trailing_from_order"] = trailingFromOrder > 0 ? .number(Double(trailingFromOrder)) : .null
        c["sl_breakeven_on_order2"] = .bool(slBreakevenOnOrder2)
        c["sl_breakeven_plus"] = .number(slBreakevenPlus)
        c["sl_after_order3"] = .number(slAfterOrder3)
        c["cycle"] = .bool(cycle)
        c["phase2_after_steps"] = .number(Double(phase2AfterSteps))
        c["add_stop_steps"] = .number(addStopSteps)
        c["time_stop_minutes"] = timeStopEnabled ? .number(Double(timeStopMinutes)) : .null
        c["max_rearms"] = .number(Double(maxRearms))

        if signalEnabled && botType != .straddle {
            var s = baseSignal
            s["type"] = .string(signalType.rawValue)
            s["timeframe"] = .string(timeframe)
            s["entry_band"] = .number(Double(entryBand))
            s["st_period"] = .number(Double(stPeriod))
            s["st_mult"] = .number(stMult)
            s["trend_ema_period"] = trendEnabled ? .number(Double(trendPeriod)) : .null
            s["trend_ema_fast"] = trendEnabled && trendFastEnabled ? .number(Double(trendFast)) : .null
            s["trend_timeframe"] = .string(trendTimeframe)
            s["donchian_entry_days"] = .number(Double(donchianEntryDays))
            s["donchian_exit_mode"] = .string(donchianExitMode)
            s["donchian_exit_days"] = .number(Double(donchianExitDays))
            s["exit_ema_period"] = .number(Double(exitEmaPeriod))
            s["atr_stop_mult"] = atrStopEnabled ? .number(atrStopMult) : .null
            s["atr_period"] = .number(Double(atrPeriod))
            s["risk_per_trade_usdt"] = atrStopEnabled ? .number(riskPerTrade) : .null
            c["entry_signal"] = .object(s)
        } else {
            c["entry_signal"] = .null
        }

        return CreateBotBody(
            name: name.trimmingCharacters(in: .whitespaces), symbol: symbol,
            side: botType == .straddle ? "NEUTRAL" : side, config: c, exchange: exchange.rawValue,
            account_id: exchange == .cryptorg ? accountId : nil,
            bybit_account_id: exchange == .bybit ? accountId : nil,
            exchange_account_id: exchange == .bitget ? accountId : nil)
    }

    // MARK: - Проверка (те же пределы, что в backend/app/schemas/bot.py)

    /// Что мешает создать бота. Пусто — можно.
    var problems: [String] {
        var out: [String] = []
        func check(_ ok: Bool, _ text: String) { if !ok { out.append(text) } }
        let trimmed = name.trimmingCharacters(in: .whitespaces)
        check(!symbol.isEmpty, "Выбери монету")
        check(!trimmed.isEmpty && trimmed.count <= 100, "Название — от 1 до 100 символов")
        check(exchange == .paper || exchange == .cryptorg || accountId != nil, "Выбери счёт \(exchange.title)")
        check((10...10_000).contains(entrySize), "Вход — от 10 до 10 000 USDT")
        check((1...125).contains(leverage), "Плечо — от 1 до 125")
        check((1...10).contains(orderCount), "Ордеров — от 1 до 10")
        check(stepPercent >= 0.5 && stepPercent <= 50, "Шаг — от 0.5 до 50%")
        check(tpPercent > 0 && tpPercent <= 100, "Тейк — больше 0 и до 100%")
        check(trailingPercent >= 0.5 && trailingPercent <= 20, "Трейлинг — от 0.5 до 20%")
        switch botType {
        case .pyramiding:
            check(pyramidingMultiplier > 0 && pyramidingMultiplier <= 3, "Множитель — больше 0 и до 3")
            check(slAfterOrder3 > 0 && slAfterOrder3 <= 50, "Стоп после 3-го ордера — больше 0 и до 50%")
            check((0...10).contains(slBreakevenPlus), "Безубыток + — от 0 до 10%")
        case .dca:
            check((1...5).contains(dcaMultiplier), "Множитель объёма DCA — от 1 до 5")
            check((1...3).contains(dcaMultiplierPrice), "Множитель шага DCA — от 1 до 3")
        case .straddle:
            check(pyramidingMultiplier > 0 && pyramidingMultiplier <= 3, "Множитель — больше 0 и до 3")
            check((1...10).contains(phase2AfterSteps), "Фаза 2 — через 1–10 шагов")
            check(addStopSteps >= 0.1 && addStopSteps <= 3, "Стоп доборов — от 0.1 до 3 шагов")
            check(!timeStopEnabled || (1...10_080).contains(timeStopMinutes), "Стоп по времени — от 1 минуты до недели")
            check((0...10).contains(maxRearms), "Перевзводов — от 0 до 10")
        }
        if botType != .straddle && slEnabled { check((0...50).contains(slInitial), "Стоп — от 0 до 50%") }
        if signalEnabled && botType != .straddle {
            if signalType == .supertrend {
                check((2...100).contains(stPeriod), "Период Supertrend — от 2 до 100")
                check(stMult > 0 && stMult <= 10, "Множитель Supertrend — больше 0 и до 10")
            }
            if signalType != .donchian && trendEnabled {
                check((2...500).contains(trendPeriod), "EMA тренда — от 2 до 500")
                if trendFastEnabled { check((2...500).contains(trendFast), "Быстрая EMA — от 2 до 500") }
            }
            if signalType == .donchian {
                check((2...200).contains(donchianEntryDays), "Канал входа — от 2 до 200 дней")
                check((2...200).contains(donchianExitMode == "ema" ? exitEmaPeriod : donchianExitDays),
                      "Выход — от 2 до 200 дней")
                if atrStopEnabled {
                    check(atrStopMult > 0 && atrStopMult <= 10, "Стоп в ATR — больше 0 и до 10")
                    check((2...100).contains(atrPeriod), "Период ATR — от 2 до 100")
                    check(riskPerTrade > 0 && riskPerTrade <= 10_000, "Риск на сделку — до 10 000 USDT")
                }
            }
        }
        return out
    }

    // MARK: - Риск

    /// Объёмы ордеров по порядку, как их посчитает бот (каждый следующий = предыдущий × множитель).
    var orderSizes: [Double] {
        let mult = botType == .dca ? dcaMultiplier : pyramidingMultiplier
        var sizes: [Double] = []
        var size = entrySize
        for _ in 0..<max(orderCount, 1) {
            sizes.append(size)
            size *= mult
        }
        return sizes
    }

    /// Максимальный объём позиции; у straddle ещё страхующая сторона на размер входа.
    var maxPosition: Double { orderSizes.reduce(0, +) + (botType == .straddle ? entrySize : 0) }
    var maxMargin: Double { maxPosition / Double(max(leverage, 1)) }

    /// Убыток, если сработает стоп первого ордера (без комиссий).
    var firstStopLoss: Double? {
        guard botType != .straddle, slEnabled, !(signalEnabled && signalType == .donchian && atrStopEnabled) else { return nil }
        return entrySize * slInitial / 100
    }

    /// Как далеко от входа последний страховочный ордер DCA (шаги растут × множитель шага).
    var dcaDepthPercent: Double {
        var depth = 0.0, step = stepPercent
        for _ in 1..<max(orderCount, 1) {
            depth += step
            step *= dcaMultiplierPrice
        }
        return depth
    }

    /// Предупреждения: создать можно, но стоит посмотреть.
    var warnings: [String] {
        var out: [String] = []
        if botType != .straddle && !slEnabled && !(signalEnabled && signalType == .donchian && atrStopEnabled) {
            out.append("Без стопа на первых ордерах — убыток до трейлинга ничем не ограничен")
        }
        if botType == .pyramiding && pyramidingMultiplier > 2 {
            out.append("Множитель ×\(pyramidingMultiplier.formatted()) — каждый добор больше прошлого вдвое и сильнее")
        }
        if cycle && exchange.isReal {
            out.append("Цикл: после закрытия бот сам войдёт снова, без подтверждения")
        }
        return out
    }
}

/// Тело POST /api/bots/
struct CreateBotBody: Encodable {
    let name: String
    let symbol: String
    let side: String
    let config: [String: JSONValue]
    let exchange: String
    let account_id: Int?
    let bybit_account_id: Int?
    let exchange_account_id: Int?
}
