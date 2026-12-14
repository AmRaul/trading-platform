import SwiftUI

// Общий стиль приложения: одни и те же карточки, заголовки и цифры на всех экранах.

extension View {
    /// Карточка: нейтральный тёмный фон (как строки списков), скругление 20, отступы 16.
    func card() -> some View {
        padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(.secondarySystemGroupedBackground), in: .rect(cornerRadius: 20))
    }
}

/// Маленький заголовок блока внутри карточки.
struct CardTitle: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(.footnote.weight(.semibold))
            .foregroundStyle(.secondary)
    }
}

/// Главная цифра экрана (капитал, итог PnL).
struct HeroNumber: View {
    let text: String
    var color: Color = .primary

    var body: some View {
        Text(text)
            .font(.system(.title, design: .rounded, weight: .bold))   // 28 pt, растёт вместе с размером текста в настройках
            .foregroundStyle(color)
            .monospacedDigit()
            .contentTransition(.numericText())
            .lineLimit(1)
            .minimumScaleFactor(0.6)
    }
}

/// Пара «подпись — значение» для сеток цифр.
struct Metric: View {
    let title: String
    let value: String
    var color: Color = .primary

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
            Text(value)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(color)
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Сетка цифр по 3 в ряд.
struct MetricsGrid<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12, alignment: .leading), count: 3),
                  alignment: .leading, spacing: 14) {
            content
        }
    }
}
