import SwiftUI

/// Главная кнопка: капсула с градиентом и свечением, при нажатии чуть сжимается.
struct PrimaryButtonStyle: ButtonStyle {
    var isLoading = false
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        ZStack {
            configuration.label
                .opacity(isLoading ? 0 : 1)
            if isLoading {
                ProgressView()
                    .tint(.white)
            }
        }
        .font(.headline)
        .foregroundStyle(.white)
        .frame(maxWidth: .infinity)
        .frame(height: 56)
        .background {
            Capsule()
                .fill(
                    LinearGradient(colors: [Color(red: 0.25, green: 0.55, blue: 1.0),
                                            Color(red: 0.15, green: 0.35, blue: 0.95)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing)
                )
                // тонкий блик сверху — кнопка выглядит объёмной
                .overlay(
                    Capsule()
                        .strokeBorder(LinearGradient(colors: [.white.opacity(0.45), .white.opacity(0.05)],
                                                     startPoint: .top, endPoint: .bottom),
                                      lineWidth: 1)
                )
                .shadow(color: Color.accentColor.opacity(isEnabled ? 0.55 : 0), radius: 18, y: 6)
        }
        .opacity(isEnabled || isLoading ? 1 : 0.45)   // во время входа не тускнеет
        .scaleEffect(configuration.isPressed ? 0.97 : 1)
        .animation(.spring(duration: 0.25), value: configuration.isPressed)
        .animation(.easeOut(duration: 0.2), value: isEnabled)
    }
}
