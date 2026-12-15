import SwiftUI

/// Поле ввода в «стекле»: иконка слева, текст, необязательная кнопка справа.
/// `isSecure` — поле пароля с глазом «показать / скрыть».
struct GlassField: View {
    let title: String
    let icon: String
    @Binding var text: String
    var isSecure = false

    @State private var reveal = false
    @FocusState private var focused: Bool

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .foregroundStyle(focused ? Color.accentColor : .secondary)
                .frame(width: 20)

            Group {
                if isSecure && !reveal {
                    SecureField(title, text: $text)
                } else {
                    TextField(title, text: $text)
                }
            }
            .focused($focused)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()

            if isSecure {
                Button {
                    reveal.toggle()
                } label: {
                    Image(systemName: reveal ? "eye.slash" : "eye")
                        .foregroundStyle(.secondary)
                        .contentTransition(.symbolEffect(.replace))
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 16)
        .frame(height: 54)
        .glassEffect(.regular, in: .rect(cornerRadius: 16))
        .overlay {
            // подсветка рамки, когда поле в фокусе
            RoundedRectangle(cornerRadius: 16)
                .strokeBorder(Color.accentColor.opacity(focused ? 0.8 : 0), lineWidth: 1.5)
        }
        .animation(.easeOut(duration: 0.2), value: focused)
        .contentShape(.rect)
        .onTapGesture { focused = true }   // тап в любом месте плашки — фокус в поле
    }
}
