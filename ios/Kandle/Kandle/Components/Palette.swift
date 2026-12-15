import SwiftUI

// Все цвета приложения — здесь. На экранах цвет называют по смыслу (`.profit`, `.warning`),
// а не по оттенку (`.green`): поменять оттенок — одна строка в этом файле.

extension ShapeStyle where Self == Color {
    // Деньги и направление
    static var profit: Color { .green }              // прибыль, LONG, «в позиции», успех
    static var loss: Color { .red }                  // убыток, SHORT, стоп, закрыть
    // Состояния
    static var warning: Color { .orange }            // предупреждение, «уже есть», переподключение
    static var danger: Color { .red }                // ошибка ввода, ошибка входа
    static var paper: Color { .purple }              // бумажный режим — не настоящие деньги
    static var awaitingSignal: Color { .purple }     // бот ждёт сигнал индикатора
    static var awaitingPrice: Color { .yellow }      // бот ждёт лимитную цену
    static var inactive: Color { .gray }             // остановлен, нейтральная кнопка
}

/// Фирменные цвета: кнопка входа, фон экрана входа, логотип.
enum Brand {
    /// Градиент главной кнопки — сверху светлее, снизу глубже.
    static let buttonGradient = [Color(hex: 0x408CFF), Color(hex: 0x2659F2)]
    /// Сетка фона экрана входа 3×3: тёмно-синие пятна на чёрном.
    static let loginMesh: [Color] = [
        .black, Color(hex: 0x0D1A40), .black,
        Color(hex: 0x080F24), Color(hex: 0x142966), .black,
        .black, Color(hex: 0x05241A), .black,
    ]
    /// Цвета частей капитала на диаграмме портфеля.
    static let series: [Color] = [.accentColor, .cyan, .green, .orange, .purple, .pink, .yellow, .mint]
}

/// Цвета графика — как на сайте (frontend BotsChartView.tsx). Страница графика (Chart/chart.html)
/// получает их отсюда же, через `json`, — своих цветов у неё нет.
enum ChartPalette {
    static let up: UInt32 = 0x16A34A                 // растущая свеча
    static let down: UInt32 = 0xDC2626               // падающая свеча
    static let profit: UInt32 = 0x22C55E             // выход в плюс
    static let loss: UInt32 = 0xEF4444               // выход в минус, стоп
    static let signal: UInt32 = 0xEAB308             // сигнал индикатора
    static let trailing: UInt32 = 0xF59E0B           // отсюда трейлинг двинет стоп
    static let bots: [UInt32] = [0x38BDF8, 0xF59E0B, 0xA78BFA, 0xF472B6, 0x34D399, 0xFB7185, 0xFACC15, 0x60A5FA]
    static let lines: [String: UInt32] = [
        "st_up": 0x22C55E, "st_down": 0xEF4444,
        "trend_ema_slow": 0xF8FAFC, "trend_ema_fast": 0xE879F9,      // EMA200 белая, быстрая — фуксия
        "mrc_mean": 0xE5E7EB, "mrc_up1": 0x64748B, "mrc_lo1": 0x64748B, "mrc_up2": 0xF97316, "mrc_lo2": 0x22D3EE,
        "donchian_entry": 0x22C55E, "donchian_exit": 0xEF4444,
    ]
    static let otherLine: UInt32 = 0x9CA3AF
    // само поле графика
    static let background: UInt32 = 0x000000
    static let text: UInt32 = 0x9CA3AF
    static let grid: UInt32 = 0x16181D
    static let border: UInt32 = 0x26292F

    static func color(_ hex: UInt32) -> Color { Color(hex: hex) }
    static func bot(_ index: Int) -> Color { Color(hex: bots[index % bots.count]) }
    static func line(_ id: String) -> Color { Color(hex: lines[id] ?? otherLine) }

    /// Те же цвета строками «#16a34a» — для страницы графика.
    static var json: String {
        func css(_ hex: UInt32) -> String { String(format: "\"#%06x\"", hex) }
        let lineItems = lines.map { "\"\($0.key)\":\(css($0.value))" }.joined(separator: ",")
        return """
        {"up":\(css(up)),"down":\(css(down)),"profit":\(css(profit)),"loss":\(css(loss)),\
        "signal":\(css(signal)),"trailing":\(css(trailing)),"other":\(css(otherLine)),\
        "background":\(css(background)),"text":\(css(text)),"grid":\(css(grid)),"border":\(css(border)),\
        "bots":[\(bots.map(css).joined(separator: ","))],"lines":{\(lineItems)}}
        """
    }
}

extension Color {
    /// Цвет из шестнадцатеричного кода, как в CSS: 0x22C55E.
    init(hex: UInt32) {
        self.init(red: Double((hex >> 16) & 0xFF) / 255,
                  green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255)
    }
}
