import SwiftUI

/// SL/TP ручной позиции: две цены, рядом — чем закончится сделка на каждой. Пустое поле — снять.
/// Проверка как на сервере: стоп лонга ниже текущей цены, тейк выше (у шорта наоборот).
struct StopsSheet: View {
    let position: TerminalPosition

    @Environment(TerminalStore.self) private var terminal
    @Environment(\.dismiss) private var dismiss
    @State private var slText = ""
    @State private var tpText = ""
    @State private var serverError: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("Вход", value: position.avg_price.price)
                    LabeledContent("Цена сейчас", value: position.mark_price.price)
                    LabeledContent("PnL сейчас") {
                        Text(position.unrealized_pnl.signedUsdt).foregroundStyle(position.unrealized_pnl.pnlColor)
                    }
                } header: {
                    HStack(spacing: 6) {
                        Text(position.symbol)
                        SideBadge(side: position.side)
                    }
                }

                Section {
                    priceField("Стоп-лосс", text: $slText, value: stopLoss)
                    priceField("Тейк-профит", text: $tpText, value: takeProfit)
                } footer: {
                    Text("Пустое поле — снять. Результат без комиссий.")
                }

                if !problems.isEmpty || serverError != nil {
                    Section {
                        ForEach(problems, id: \.self) { problem in
                            Label(problem, systemImage: "xmark.octagon").foregroundStyle(.danger)
                        }
                        if let serverError {
                            Label("Биржа: \(serverError)", systemImage: "exclamationmark.triangle").foregroundStyle(.danger)
                        }
                    }
                }
            }
            .navigationTitle("TP / SL")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Отмена") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Сохранить") { save() }
                        .disabled(!problems.isEmpty || !hasChanges || terminal.isWorking)
                }
            }
            .onAppear {
                slText = position.stop_loss?.plain ?? ""
                tpText = position.take_profit?.plain ?? ""
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func priceField(_ title: String, text: Binding<String>, value: PriceInput) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            LabeledContent(title) {
                TextField("нет", text: text)
                    .keyboardType(.decimalPad)
                    .multilineTextAlignment(.trailing)
                    .monospacedDigit()
                    .foregroundStyle(value == .invalid ? .danger : .primary)
            }
            if case .price(let price) = value {
                let pnl = StopsRule.pnl(isLong: position.isLong, size: position.size, avg: position.avg_price, at: price)
                Text("Закроется с результатом \(pnl.signedUsdt)")
                    .font(.caption)
                    .foregroundStyle(pnl.pnlColor)
            }
        }
    }

    // MARK: - Разбор полей

    private var stopLoss: PriceInput { PriceInput(slText) }
    private var takeProfit: PriceInput { PriceInput(tpText) }

    private var problems: [String] {
        var out: [String] = []
        if stopLoss == .invalid { out.append("Стоп: нужно число больше нуля") }
        if takeProfit == .invalid { out.append("Тейк: нужно число больше нуля") }
        out += StopsRule.errors(isLong: position.isLong, mark: position.mark_price,
                                stopLoss: stopLoss.value, takeProfit: takeProfit.value)
        return out
    }

    /// Что отправить серверу: nil — не менять, 0 — снять, иначе новая цена.
    private func change(_ parsed: PriceInput, current: Double?) -> Double? {
        switch parsed {
        case .empty: return current == nil ? nil : 0
        case .price(let v): return v == current ? nil : v
        case .invalid: return nil
        }
    }

    private var hasChanges: Bool {
        change(stopLoss, current: position.stop_loss) != nil || change(takeProfit, current: position.take_profit) != nil
    }

    private func save() {
        let sl = change(stopLoss, current: position.stop_loss)
        let tp = change(takeProfit, current: position.take_profit)
        serverError = nil
        Task {
            if let error = await terminal.setStops(position, stopLoss: sl, takeProfit: tp) {
                serverError = error
            } else {
                dismiss()
            }
        }
    }
}
