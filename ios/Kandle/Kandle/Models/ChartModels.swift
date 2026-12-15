import Foundation

// Ответ GET /api/analytics/chart — тот же, что рисует сайт на /chart.
// Время везде — секунды Unix (UTC), начало свечи.

struct BotsChart: Decodable {
    let symbol: String
    let timeframe: String
    let candles: [Candle]
    let bots: [ChartBot]
    let orders: [ChartOrder]
    let exits: [ChartExit]
    let open_positions: [ChartPosition]

    /// Длина свечи в секундах: "15" → 900, "D" → 86400.
    var barSeconds: Int { timeframe == "D" ? 86_400 : (Int(timeframe) ?? 15) * 60 }

    /// Событие (ордер, выход) → начало свечи, в которую оно попало: значки должны стоять на свечах.
    func barTime(_ time: Int) -> Int { time / barSeconds * barSeconds }
}

struct Candle: Decodable, Identifiable {
    var time: Int
    var open: Double
    var high: Double
    var low: Double
    var close: Double

    var id: Int { time }
    var date: Date { Date(timeIntervalSince1970: TimeInterval(time)) }
    var isUp: Bool { close >= open }
}

struct ChartBot: Decodable, Identifiable {
    let id: Int
    let name: String
    let exchange: String
    let side: String
    let overlay: Overlay?
    /// Почему индикаторов нет: «индикаторы бота — на ТФ 15» или «бот без сигнала входа».
    let overlay_note: String?

    struct Overlay: Decodable {
        let lines: [Line]
        let signals: [Signal]
    }

    /// Линия индикатора: MRC, Supertrend, EMA тренда, каналы Donchian.
    struct Line: Decodable {
        let id: String          // mrc_mean, st_up, trend_ema_slow, donchian_entry…
        let name: String        // подпись для легенды
        let style: String       // line / step
        let points: [Point]
    }

    struct Point: Decodable {
        let time: Int
        let value: Double
    }

    /// Бар, на котором сработал бы сигнал бота (тем же кодом, что у живого бота).
    struct Signal: Decodable {
        let time: Int
        let price: Double
        let kind: String        // entry / exit
        let reason: String
    }
}

struct ChartOrder: Decodable {
    let bot_id: Int
    let time: Int
    let price: Double
    let size: Double
    let side: String            // BUY / SELL
    let order_number: Int
}

struct ChartExit: Decodable {
    let bot_id: Int
    let time: Int
    let price: Double
    let reason: String
    let pnl: Double
    let pnl_percent: Double
    let total_orders: Int
}

/// Открытая позиция: уровни, которые рисуем горизонтальными линиями.
struct ChartPosition: Decodable {
    let bot_id: Int
    let average_price: Double?
    let current_sl: Double?
    let take_profit: Double?
    let trailing_from: Double?  // с этой цены трейлинг начнёт двигать стоп
    let planned_orders: [Planned]?

    struct Planned: Decodable {
        let number: Int
        let price: Double
        let size_usdt: Double
    }
}
