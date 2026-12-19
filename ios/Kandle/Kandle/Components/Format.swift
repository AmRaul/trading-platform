import SwiftUI

// Форматирование чисел и общие мелкие элементы для всех экранов.

extension Double {
    /// 1 234.56 $ — суммы в USDT
    var usdt: String {
        formatted(.number.precision(.fractionLength(2)).grouping(.automatic)) + " $"
    }

    /// +12.34 $ / −5.00 $ — со знаком, для PnL
    var signedUsdt: String {
        (self > 0 ? "+" : self < 0 ? "−" : "") + abs(self).usdt
    }

    /// Цена: значащих знаков столько, сколько нужно (BTC 97 123.5, PEPE 0.00001234)
    var price: String {
        let digits = self >= 1000 ? 1 : self >= 1 ? 4 : 8
        return formatted(.number.precision(.significantDigits(1...max(digits + 2, 6))).grouping(.automatic))
    }

    /// Цена для поля ввода: без пробелов-разделителей, точка — 187.42
    var plain: String {
        formatted(.number.precision(.significantDigits(1...10)).grouping(.never).locale(Locale(identifier: "en_US_POSIX")))
    }

    /// Цвет прибыли / убытка
    var pnlColor: Color { self > 0 ? .profit : self < 0 ? .loss : .secondary }
}

/// Плашка LONG / SHORT
struct SideBadge: View {
    let side: String

    var body: some View {
        Text(side)
            .font(.caption2.weight(.bold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .foregroundStyle(color)
            .background(color.opacity(0.15), in: .capsule)
    }

    private var color: Color {
        switch side {
        case "LONG", "Buy": .profit
        case "SHORT", "Sell": .loss
        default: .warning
        }
    }
}

/// Плашка биржи: paper подсвечиваем — это не настоящие деньги
struct ExchangeBadge: View {
    let exchange: String

    var body: some View {
        Text(exchange == "paper" ? "бумага" : exchange.capitalized)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .foregroundStyle(exchange == "paper" ? .paper : .secondary)
            .background((exchange == "paper" ? Color.paper : .inactive).opacity(0.15), in: .capsule)
    }
}

enum Labels {
    static func botState(_ state: String) -> String {
        switch state {
        case "IDLE": "ждёт сигнал"
        case "SIGNAL": "сигнал"
        case "PYRAMIDING": "в позиции"
        case "WAITING": "ожидание"
        case "STRADDLE": "стрэддл"
        case "BASKET": "корзина"
        default: state.lowercased()
        }
    }

    static func botType(_ type: String?) -> String {
        switch type {
        case "pyramiding", nil: "Пирамидинг"
        case "dca": "DCA"
        case "straddle": "Стрэддл"
        default: type ?? "—"
        }
    }

    /// "15" → 15м, "240" → 4ч, "D" → 1д
    static func timeframe(_ tf: String) -> String {
        if tf == "D" { return "1д" }
        guard let minutes = Int(tf) else { return tf }
        return minutes >= 60 ? "\(minutes / 60)ч" : "\(minutes)м"
    }

    static func exitReason(_ reason: String) -> String {
        switch reason {
        case "TP_HIT": "тейк"
        case "SL_HIT": "стоп"
        case "TRAILING_STOP": "трейлинг-стоп"
        case "SIGNAL_EXIT": "выход по сигналу"
        case "MANUAL_CLOSE": "закрыта вручную"
        default: reason.lowercased().replacingOccurrences(of: "_", with: " ")
        }
    }
}
