import SwiftUI

/// Строка формы с числом: «Шаг ……… 4 %».
///
/// Почему не `TextField(value:format:)`: тот записывает число только когда поле теряет фокус —
/// нажал «Создать», не закрыв клавиатуру, и ушло старое значение. Здесь текст разбирается на
/// каждое нажатие; запятая тоже считается (русская клавиатура).
struct NumberRow: View {
    let title: String
    @Binding var value: Double
    var suffix = ""
    var integer = false

    @State private var text = ""

    var body: some View {
        LabeledContent(title) {
            HStack(spacing: 4) {
                TextField("0", text: $text)
                    .keyboardType(integer ? .numberPad : .decimalPad)
                    .multilineTextAlignment(.trailing)
                    .monospacedDigit()
                    .frame(maxWidth: 100)
                    .foregroundStyle(parsed(text) == nil ? .danger : .primary)
                if !suffix.isEmpty {
                    Text(suffix).foregroundStyle(.secondary)
                }
            }
        }
        .onAppear { text = Self.format(value) }
        .onChange(of: text) { _, newText in
            if let v = parsed(newText), v != value { value = v }
        }
        // значение поменяли снаружи (выбрали шаблон, сменили тип) — показываем новое
        .onChange(of: value) { _, newValue in
            if parsed(text) != newValue { text = Self.format(newValue) }
        }
    }

    private func parsed(_ s: String) -> Double? {
        let v = Double(s.replacingOccurrences(of: ",", with: ".").trimmingCharacters(in: .whitespaces))
        guard let v, v.isFinite else { return nil }
        return integer ? v.rounded() : v
    }

    private static func format(_ v: Double) -> String {
        v.formatted(.number.precision(.fractionLength(0...4)).grouping(.never).locale(Locale(identifier: "en_US_POSIX")))
    }
}

extension Binding where Value == Int {
    /// Целое как Double — чтобы целые поля шли через тот же NumberRow.
    var asDouble: Binding<Double> {
        Binding<Double>(get: { Double(wrappedValue) }, set: { wrappedValue = Int(Swift.min(Swift.max($0, -1e9), 1e9)) })   // Int(1e30) уронил бы приложение
    }
}
