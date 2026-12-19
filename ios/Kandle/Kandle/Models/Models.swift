import Foundation

// Структуры под JSON сервера. Имена полей — как в API (snake_case), чтобы не писать
// переименования; `Identifiable` нужен спискам SwiftUI (`id` у каждой строки).

// MARK: - Боты  (GET /api/bots)

struct Bot: Decodable, Identifiable {
    let id: Int
    let name: String
    let symbol: String
    let side: String              // LONG / SHORT / NEUTRAL (straddle)
    let state: String             // IDLE, SIGNAL, PYRAMIDING, WAITING, STRADDLE, BASKET…
    let is_active: Bool           // старое поле, сервер его не обновляет — смотреть isRunning
    let total_pnl: Double
    let exchange: String          // cryptorg / bybit / bitget / paper
    let forward_test: String?
    let created_at: Date
    let started_at: Date?
    let open_position: OpenPosition?
    let config: BotConfig?
    let limit_entry_price: Double?
    // к какому счёту привязан: у каждой биржи своё поле
    let account_id: Int?             // cryptorg
    let bybit_account_id: Int?       // bybit
    let exchange_account_id: Int?    // bitget
    let basket: BasketState?         // только у корзины: ноги и итоги

    /// id счёта этого бота на его бирже (paper — нет счёта)
    var accountRef: String? {
        switch exchange {
        case "bybit": bybit_account_id.map { "bybit-\($0)" }
        case "bitget": exchange_account_id.map { "bitget-\($0)" }
        case "cryptorg": account_id.map { "cryptorg-\($0)" }
        default: nil
        }
    }

    /// Работает ли бот — как на сайте: остановлен только в IDLE
    var isRunning: Bool { state != "IDLE" }
    var isPaper: Bool { exchange == "paper" }
    var isStraddle: Bool { config?.bot_type == "straddle" }
    var isBasket: Bool { config?.bot_type == "basket" }
}

/// Состояние корзины (runtime_state + живой снимок сервера, services/basket_runner.py)
struct BasketState: Decodable {
    let legs: [BasketLeg]?
    let unrealized_pnl: Double?
    let realized: Double?             // зафиксировано на ребалансировках
    let rebalances: Int?
    let next_rebalance_ms: Double?
    let failed_opens: [String]?
    let last_error: String?

    var nextRebalance: Date? {
        guard let ms = next_rebalance_ms, ms > 0 else { return nil }
        return Date(timeIntervalSince1970: ms / 1000)
    }
}

/// Одна монета корзины: объём в USDT, цена входа, PnL по последней цене сервера
struct BasketLeg: Decodable, Identifiable {
    let symbol: String
    let side: String
    let size_usdt: Double
    let entry_price: Double
    let price: Double?
    let unrealized_pnl: Double?

    var id: String { symbol }
}

/// Настройки стратегии (часть полей StrategyConfig бэкенда — только то, что показываем).
struct BotConfig: Decodable {
    let bot_type: String?              // pyramiding / dca / straddle
    let order_count: Int?
    let entry_size_usdt: Double?
    let step_percent: Double?
    let leverage: Int?
    let pyramiding_multiplier: Double?
    let dca_multiplier: Double?
    let sl_initial: Double?            // nil — стоп выключен
    let use_trailing: Bool?
    let trailing_percent: Double?
    let tp_percent: Double?
    let cycle: Bool?
    let entry_signal: EntrySignal?

    struct EntrySignal: Decodable {
        let type: String?              // mrc / supertrend / donchian
        let timeframe: String?         // минуты: "15", "240"…
        let trend_ema_period: Int?
        let trend_timeframe: String?   // "60", "240", "D"
        let donchian_entry_days: Int?
        let donchian_exit_days: Int?
    }
}

struct OpenPosition: Decodable {
    let average_price: Double?
    let current_sl: Double?
    let total_size: Double
    let order_count: Int
    let unrealized_pnl: Double
    let last_order_price: Double?
    let opened_at: Date
}

// MARK: - Сделки  (GET /api/trades, /api/trades/bot/{id})

struct Trade: Decodable, Identifiable {
    let id: Int
    let bot_id: Int
    let symbol: String
    let side: String
    let entry_price: Double
    let average_price: Double
    let exit_price: Double
    let exit_reason: String
    let pnl: Double
    let pnl_percent: Double
    let fees: Double?
    let total_orders: Int
    let opened_at: Date
    let closed_at: Date
}

// MARK: - Счета бирж  (GET /api/terminal/accounts)

struct TradingAccount: Decodable, Identifiable {
    let account_id: Int
    let name: String
    let exchange: String       // bybit / bitget / cryptorg
    let testnet: Bool
    let warning: String?
    /// Что умеет биржа в терминале (у Cryptorg — только рынок и закрытие целиком).
    let capabilities: TerminalCaps?

    var id: String { "\(exchange)-\(account_id)" }
    var caps: TerminalCaps { capabilities ?? .none }

    enum CodingKeys: String, CodingKey {
        case name, exchange, testnet, warning, capabilities
        case account_id = "id"
    }
}

/// Ответ проверки ключа Cryptorg  (POST /api/accounts/{id}/check)
struct AccountCheck: Decodable {
    let ok: Bool
    let error: String?
    let read_only: Bool?
    let positions: [CheckPosition]?

    struct CheckPosition: Decodable {
        let symbol: String
        let side: String
    }
}

// MARK: - Портфель  (GET /api/portfolio/exchanges)

struct Portfolio: Decodable {
    let accounts: [ExchangeAccount]
    let paper: PaperBlock
    let summary: Summary

    struct Summary: Decodable {
        let equity_usdt: Double
        let other_usdt: Double
        let total_usdt: Double
        let open_positions: Int
        let unrealized_pnl: Double
    }

    struct PaperBlock: Decodable {
        let positions: [PortfolioPosition]
        let unrealized_pnl: Double
        let value_usdt: Double
    }
}

struct ExchangeAccount: Decodable, Identifiable {
    let kind: String              // bybit / cryptorg / bitget
    let account_id: Int
    let name: String
    let ok: Bool
    let error: String?
    let balance: Balance?
    let balance_error: String?
    let positions: [PortfolioPosition]
    /// Деньги вне торгового счёта: "funding" (Финансирование), "earn" (Earn). Есть только у Bybit.
    let other_wallets: [String: Wallet]?

    /// id счёта уникален только внутри биржи (у Bybit и Cryptorg может быть по счёту №1),
    /// поэтому для списка склеиваем с биржей
    var id: String { "\(kind)-\(account_id)" }

    /// Кошельки в порядке показа: сначала Финансирование, потом Earn
    var wallets: [(key: String, wallet: Wallet)] {
        (other_wallets ?? [:]).sorted { $0.key == "funding" && $1.key != "funding" }
            .map { (key: $0.key, wallet: $0.value) }
    }

    // в JSON поле называется "id" — читаем его в account_id
    enum CodingKeys: String, CodingKey {
        case kind, name, ok, error, balance, balance_error, positions, other_wallets
        case account_id = "id"
    }

    struct Balance: Decodable {
        let equity: Double?       // всё на торговом счёте с учётом открытых позиций
        let wallet: Double?       // без нереализованного PnL
        let available: Double?    // свободно для новых ордеров
        let margin: Double?       // занято под позиции
        let unrealized_pnl: Double?
    }

    struct Wallet: Decodable {
        let title: String         // «Финансирование» / «Earn»
        let ok: Bool
        let error: String?
        let coins: [Coin]
        let usd_total: Double

        struct Coin: Decodable, Identifiable {
            let coin: String
            let amount: Double
            let usd: Double?      // nil — цену монеты не нашли, в сумму не вошла
            var id: String { coin }
        }
    }
}

struct PortfolioPosition: Decodable, Identifiable {
    let symbol: String
    let side: String
    let size: Double?
    let avg_price: Double?
    let mark_price: Double?
    let unrealized_pnl: Double?
    let stop_loss: Double?
    let bot: BotRef?

    var id: String { "\(symbol)-\(side)-\(bot?.bot_id ?? 0)" }

    struct BotRef: Decodable {
        let bot_id: Int
        let name: String
    }
}
