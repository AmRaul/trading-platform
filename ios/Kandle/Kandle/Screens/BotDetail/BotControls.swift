import SwiftUI

/// Управление ботом — те же действия, что на сайте, в зависимости от состояния:
/// IDLE → войти сейчас / ждать сигнал / лимит;  SIGNAL, WAITING → отменить ожидание;  в позиции → закрыть.
///
/// Защита: каждое действие — через подтверждение; для реальных денег ещё и Face ID.
/// Боты форвард-теста только для просмотра: их не трогаем по правилам теста.
struct BotControls: View {
    let bot: Bot
    /// вызывается после успешного действия — экран перезагружает бота
    let onDone: () async -> Void

    @Environment(AppLock.self) private var lock

    @State private var pending: BotAction?
    @State private var askLimitPrice = false
    @State private var limitPriceText = ""
    @State private var isWorking = false
    @State private var errorText: String?
    @State private var succeeded = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            CardTitle("Управление")
            content
            if !bot.isPaper {
                Label("Реальные деньги — подтверждение через \(lock.biometryName)", systemImage: lock.biometryIcon)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .card()
        .disabled(isWorking)
        .confirmationDialog(pending?.title ?? "", isPresented: isConfirming, titleVisibility: .visible,
                            presenting: pending) { action in
            Button(action.confirmTitle, role: action.isDestructive ? .destructive : nil) {
                Task { await perform(action) }
            }
            Button("Отмена", role: .cancel) {}
        } message: { action in
            Text(action.message(bot: bot))
        }
        .alert("Лимитный вход", isPresented: $askLimitPrice) {
            TextField("Цена", text: $limitPriceText)
                .keyboardType(.decimalPad)
            Button("Поставить") {
                if let price = Double(limitPriceText.replacingOccurrences(of: ",", with: ".")), price > 0 {
                    Task { await perform(.limit(price)) }
                } else {
                    errorText = "Цена должна быть числом больше нуля"
                }
            }
            Button("Отмена", role: .cancel) {}
        } message: {
            Text("\(bot.symbol) \(bot.side): бот войдёт, когда цена дойдёт до указанной.")
        }
        .alert("Не получилось", isPresented: hasError) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(errorText ?? "")
        }
        .sensoryFeedback(.success, trigger: succeeded)
    }

    @ViewBuilder
    private var content: some View {
        switch bot.state {
        case "IDLE":
            ActionButton(title: bot.isStraddle ? "Запустить сейчас" : "Войти сейчас",
                         icon: "play.fill", color: .profit, isWorking: isWorking) {
                pending = .enterNow
            }
            if bot.config?.entry_signal != nil && !bot.isStraddle {
                ActionButton(title: "Ждать сигнал · \(bot.config?.entryDescription ?? "")",
                             icon: "waveform.path.ecg", color: .awaitingSignal, isWorking: isWorking) {
                    pending = .waitSignal
                }
            }
            if !bot.isStraddle {
                ActionButton(title: "Лимитный вход", icon: "clock", color: .accentColor, isWorking: isWorking) {
                    limitPriceText = ""
                    askLimitPrice = true
                }
            }

        case "SIGNAL":
            Label("Жду сигнал \(bot.config?.entryDescription ?? "")", systemImage: "waveform.path.ecg")
                .font(.subheadline)
                .foregroundStyle(.awaitingSignal)
            ActionButton(title: "Перестать ждать", icon: "xmark", color: .inactive, isWorking: isWorking) {
                pending = .cancel
            }

        case "WAITING":
            Label("Жду цену \(bot.limit_entry_price?.price ?? "—")", systemImage: "clock")
                .font(.subheadline)
                .foregroundStyle(.awaitingPrice)
            ActionButton(title: "Отменить лимит", icon: "xmark", color: .inactive, isWorking: isWorking) {
                pending = .cancel
            }

        default:   // PYRAMIDING, STRADDLE — в позиции
            ActionButton(title: "Закрыть позицию", icon: "stop.fill", color: .loss, isWorking: isWorking) {
                pending = .close
            }
        }
    }

    private func perform(_ action: BotAction) async {
        // реальные деньги — подтвердить Face ID
        if !bot.isPaper {
            guard await AppLock.authenticate(reason: "\(action.title) — \(bot.symbol)") else { return }
        }
        isWorking = true
        defer { isWorking = false }
        do {
            try await APIClient.shared.post(action.path, body: action.body(botId: bot.id))
            succeeded += 1
            await onDone()
        } catch {
            errorText = error.localizedDescription
        }
    }

    // Binding из опционала: диалог открыт, пока есть `pending`
    private var isConfirming: Binding<Bool> {
        Binding(get: { pending != nil }, set: { if !$0 { pending = nil } })
    }

    private var hasError: Binding<Bool> {
        Binding(get: { errorText != nil }, set: { if !$0 { errorText = nil } })
    }
}

// MARK: - Действия

enum BotAction {
    case enterNow, waitSignal, limit(Double), cancel, close

    var title: String {
        switch self {
        case .enterNow: "Войти сейчас"
        case .waitSignal: "Ждать сигнал"
        case .limit: "Лимитный вход"
        case .cancel: "Отменить ожидание"
        case .close: "Закрыть позицию"
        }
    }

    var confirmTitle: String {
        switch self {
        case .enterNow: "Войти по рынку"
        case .waitSignal: "Ждать сигнал"
        case .limit: "Поставить лимит"
        case .cancel: "Отменить"
        case .close: "Закрыть по рынку"
        }
    }

    var isDestructive: Bool {
        if case .close = self { return true }
        return false
    }

    func message(bot: Bot) -> String {
        let money = bot.isPaper ? "Бумажный бот — без реальных денег." : "Реальные деньги на \(bot.exchange.capitalized)."
        switch self {
        case .enterNow: return "\(bot.symbol) \(bot.side): первый ордер по рынку на \(bot.config?.entry_size_usdt?.usdt ?? "размер из настроек"). \(money)"
        case .waitSignal: return "\(bot.symbol) \(bot.side): бот сам войдёт по сигналу. \(money)"
        case .limit(let price): return "\(bot.symbol) \(bot.side): вход по цене \(price.price). \(money)"
        case .cancel: return "Бот перестанет ждать вход и вернётся в ожидание команды."
        case .close:
            let pnl = bot.open_position.map { " Сейчас PnL \($0.unrealized_pnl.signedUsdt)." } ?? ""
            return "\(bot.symbol) \(bot.side): вся позиция закроется по рынку.\(pnl) \(money)"
        }
    }

    var path: String {
        switch self {
        case .enterNow: "/api/trading/entry"
        case .waitSignal: "/api/trading/entry/signal"
        case .limit: "/api/trading/entry/limit"
        case .cancel: "/api/trading/entry/cancel"
        case .close: "/api/trading/close"
        }
    }

    struct Body: Encodable {
        let bot_id: Int
        var account_balance: Double?   // nil-поля в JSON не попадают
        var limit_price: Double?
    }

    func body(botId: Int) -> Body {
        switch self {
        case .enterNow: Body(bot_id: botId, account_balance: 0)   // как на сайте: размер берётся из настроек бота
        case .limit(let price): Body(bot_id: botId, limit_price: price)
        default: Body(bot_id: botId)
        }
    }
}

/// Кнопка действия: цветная иконка + текст на тёмной плашке, при выполнении — спиннер.
private struct ActionButton: View {
    let title: String
    let icon: String
    let color: Color
    let isWorking: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: icon)
                    .font(.footnote.weight(.bold))
                    .foregroundStyle(color)
                    .frame(width: 18)
                Text(title)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(.primary)
                    .lineLimit(1)
                Spacer()
                if isWorking { ProgressView().controlSize(.small) }
            }
            .padding(.horizontal, 14)
            .frame(height: 44)
            .background(color.opacity(0.12), in: .rect(cornerRadius: 12))
        }
        .buttonStyle(.plain)
    }
}

extension BotConfig {
    /// «MRC 15м», «Supertrend 4ч», «Donchian 20/10 дн.»
    var entryDescription: String {
        guard let signal = entry_signal else { return "вручную / лимит" }
        let timeframe = signal.timeframe.map { " " + Labels.timeframe($0) } ?? ""
        switch signal.type {
        case "donchian": return "Donchian \(signal.donchian_entry_days ?? 20)/\(signal.donchian_exit_days ?? 10) дн."
        case "supertrend": return "Supertrend" + timeframe
        case "mrc": return "MRC" + timeframe
        default: return (signal.type ?? "сигнал") + timeframe
        }
    }
}
