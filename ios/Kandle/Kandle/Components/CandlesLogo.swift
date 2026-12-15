import SwiftUI

/// Логотип: три свечи — зелёная, красная, зелёная. Рисуем фигурами, без картинок.
struct CandlesLogo: View {
    var height: CGFloat = 56

    // (низ тени, низ тела, верх тела, верх тени) — доли от высоты; рост: true = зелёная
    private let candles: [(wickLow: CGFloat, bodyLow: CGFloat, bodyHigh: CGFloat, wickHigh: CGFloat, up: Bool)] = [
        (0.20, 0.30, 0.62, 0.72, true),
        (0.10, 0.22, 0.48, 0.58, false),
        (0.28, 0.40, 0.88, 1.00, true),
    ]

    var body: some View {
        HStack(alignment: .bottom, spacing: height * 0.14) {
            ForEach(candles.indices, id: \.self) { i in
                let c = candles[i]
                let color: Color = c.up ? .profit : .loss
                ZStack(alignment: .bottom) {
                    // тень (фитиль)
                    Capsule()
                        .fill(color.opacity(0.7))
                        .frame(width: height * 0.04, height: height * (c.wickHigh - c.wickLow))
                        .offset(y: -height * c.wickLow)
                    // тело
                    RoundedRectangle(cornerRadius: height * 0.04)
                        .fill(color.gradient)
                        .frame(width: height * 0.18, height: height * (c.bodyHigh - c.bodyLow))
                        .offset(y: -height * c.bodyLow)
                }
                .frame(height: height, alignment: .bottom)
            }
        }
        .shadow(color: Color.profit.opacity(0.35), radius: 12)
    }
}

#Preview {
    CandlesLogo(height: 80)
        .padding()
        .preferredColorScheme(.dark)
}
