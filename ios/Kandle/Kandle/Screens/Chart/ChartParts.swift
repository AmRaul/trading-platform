import SwiftUI

/// Строка над графиком: цены выбранной (или последней) свечи и изменение к предыдущей.
struct CandleInfo: View {
    let candle: Candle?
    let previous: Candle?

    var body: some View {
        if let candle {
            let change = previous.map { (candle.close - $0.close) / $0.close * 100 } ?? 0
            HStack(spacing: 10) {
                Text(candle.date.formatted(.dateTime.day().month(.abbreviated).hour().minute()))
                    .foregroundStyle(.secondary)
                item("O", candle.open)
                item("H", candle.high)
                item("L", candle.low)
                item("C", candle.close)
                Text(String(format: "%+.2f%%", change))
                    .foregroundStyle(change >= 0 ? .profit : .loss)
            }
            .font(.caption2.monospacedDigit())
            .lineLimit(1)
            .minimumScaleFactor(0.7)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func item(_ title: String, _ value: Double) -> some View {
        HStack(spacing: 2) {
            Text(title).foregroundStyle(.tertiary)
            Text(value.price)
        }
    }
}

/// Значок для легенды — такой же, как на графике: стрелка ордера, квадрат выхода, точка сигнала.
struct MarkerSymbol: View {
    enum Kind { case order(buy: Bool), exit, signal }
    let kind: Kind
    let color: Color

    var body: some View {
        switch kind {
        case .order(let buy):
            Image(systemName: buy ? "arrowtriangle.up.fill" : "arrowtriangle.down.fill")
                .imageScale(.small)
                .font(.caption2)
                .foregroundStyle(color)
        case .exit:
            RoundedRectangle(cornerRadius: 1.5)
                .fill(color)
                .frame(width: 7, height: 7)
        case .signal:
            Circle()
                .fill(color)
                .frame(width: 5, height: 5)
        }
    }
}
