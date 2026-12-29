import SwiftUI

// Секции формы нового бота. Каждая получает черновик через @Binding — правит его напрямую,
// а проверки и итог риска (в BotFormView) пересчитываются сами.

/// Объём и сетка: вход, плечо, число ордеров, шаг, множители.
struct SizeSection: View {
    @Binding var draft: BotDraft

    var body: some View {
        Section("Объём и сетка") {
            NumberRow(title: "Вход", value: $draft.entrySize, suffix: "USDT")
            Stepper(value: $draft.leverage, in: 1...125) {
                LabeledContent("Плечо", value: "×\(draft.leverage)")
            }
            Stepper(value: $draft.orderCount, in: 1...10) {
                LabeledContent(draft.botType == .straddle ? "Ордеров рабочей стороны" : "Ордеров (со входом)",
                               value: "\(draft.orderCount)")
            }
            NumberRow(title: draft.botType == .dca ? "Шаг усреднения" : "Шаг добора", value: $draft.stepPercent, suffix: "%")
            if draft.botType == .dca {
                NumberRow(title: "Множитель объёма", value: $draft.dcaMultiplier, suffix: "×")
                NumberRow(title: "Множитель шага", value: $draft.dcaMultiplierPrice, suffix: "×")
            } else {
                NumberRow(title: "Множитель добора", value: $draft.pyramidingMultiplier, suffix: "×")
            }
        }
    }
}

/// Выход: стоп, тейк, трейлинг, безубыток, цикл (пирамидинг и DCA).
struct ExitSection: View {
    @Binding var draft: BotDraft
    @State private var showDetails = false

    var body: some View {
        Section {
            Toggle("Стоп на первых ордерах", isOn: $draft.slEnabled)
            if draft.slEnabled {
                NumberRow(title: "Стоп", value: $draft.slInitial, suffix: "%")
            }
            NumberRow(title: "Тейк-профит", value: $draft.tpPercent, suffix: "%")
            Toggle("Трейлинг-стоп", isOn: $draft.useTrailing)
            if draft.useTrailing {
                NumberRow(title: "Трейлинг", value: $draft.trailingPercent, suffix: "%")
                if draft.botType == .pyramiding {
                    Picker("Трейлинг с ордера", selection: $draft.trailingFromOrder) {
                        Text("Авто").tag(0)
                        ForEach(1...5, id: \.self) { Text("\($0)-го").tag($0) }
                    }
                }
            }
            if draft.botType == .pyramiding {
                DisclosureGroup("Безубыток и стоп после доборов", isExpanded: $showDetails) {
                    Toggle("Безубыток на 2-м ордере", isOn: $draft.slBreakevenOnOrder2)
                    NumberRow(title: "Безубыток +", value: $draft.slBreakevenPlus, suffix: "%")
                    NumberRow(title: "Стоп после 3-го ордера", value: $draft.slAfterOrder3, suffix: "%")
                }
            }
            Toggle("Цикл (перезапуск после закрытия)", isOn: $draft.cycle)
        } header: {
            Text("Выход")
        } footer: {
            if draft.botType == .pyramiding {
                Text("Стоп защищает 1–2 ордер. Безубыток, стоп после 3-го и трейлинг работают отдельно.")
            }
        }
    }
}

/// Параметры straddle вместо обычного выхода.
struct StraddleSection: View {
    @Binding var draft: BotDraft

    var body: some View {
        Section {
            NumberRow(title: "Тейк-профит", value: $draft.tpPercent, suffix: "%")
            NumberRow(title: "Трейлинг", value: $draft.trailingPercent, suffix: "%")
            Stepper(value: $draft.phase2AfterSteps, in: 1...10) {
                LabeledContent("Фаза 2 через", value: "\(draft.phase2AfterSteps) шаг.")
            }
            NumberRow(title: "Стоп доборов", value: $draft.addStopSteps, suffix: "шага")
            Toggle("Стоп по времени", isOn: $draft.timeStopEnabled)
            if draft.timeStopEnabled {
                NumberRow(title: "Нет фазы 2 за", value: $draft.timeStopMinutes.asDouble, suffix: "мин", integer: true)
            }
            Stepper(value: $draft.maxRearms, in: 0...10) {
                LabeledContent("Перевзводов", value: "\(draft.maxRearms)")
            }
            Toggle("Цикл (перезапуск после закрытия)", isOn: $draft.cycle)
        } header: {
            Text("Straddle")
        } footer: {
            Text("Тейк 100% — без тейка. Фаза 2: минусовая сторона закрывается, дальше трейлинг. Стоп доборов: 1 — в точке запуска.")
        }
    }
}

/// Вход по сигналу индикатора: MRC, Supertrend или Donchian, фильтр тренда.
struct SignalSection: View {
    @Binding var draft: BotDraft

    var body: some View {
        Section {
            Toggle("Вход по сигналу", isOn: $draft.signalEnabled)
            if draft.signalEnabled {
                Picker("Сигнал", selection: $draft.signalType) {
                    ForEach(BotDraft.SignalType.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                Picker("Таймфрейм", selection: $draft.timeframe) {
                    ForEach(BotDraft.signalTimeframes, id: \.self) { Text(Labels.timeframe($0)).tag($0) }
                }

                switch draft.signalType {
                case .mrc:
                    Stepper(value: $draft.entryBand, in: 1...3) {
                        LabeledContent("Полоса MRC", value: "\(draft.entryBand)")
                    }
                case .supertrend:
                    NumberRow(title: "Период ST", value: $draft.stPeriod.asDouble, integer: true)
                    NumberRow(title: "Множитель ST", value: $draft.stMult)
                case .donchian:
                    NumberRow(title: "Канал входа", value: $draft.donchianEntryDays.asDouble, suffix: "дн.", integer: true)
                    Picker("Выход", selection: $draft.donchianExitMode) {
                        Text("Канал").tag("channel")
                        Text("EMA дневок").tag("ema")
                    }
                    .pickerStyle(.segmented)
                    if draft.donchianExitMode == "ema" {
                        NumberRow(title: "EMA выхода", value: $draft.exitEmaPeriod.asDouble, suffix: "дн.", integer: true)
                    } else {
                        NumberRow(title: "Канал выхода", value: $draft.donchianExitDays.asDouble, suffix: "дн.", integer: true)
                    }
                    Toggle("Стоп от ATR и размер из риска", isOn: $draft.atrStopEnabled)
                    if draft.atrStopEnabled {
                        NumberRow(title: "Стоп", value: $draft.atrStopMult, suffix: "ATR")
                        NumberRow(title: "Период ATR", value: $draft.atrPeriod.asDouble, suffix: "дн.", integer: true)
                        NumberRow(title: "Риск на сделку", value: $draft.riskPerTrade, suffix: "USDT")
                    }
                }

                if draft.signalType != .donchian {
                    Toggle("Фильтр тренда EMA", isOn: $draft.trendEnabled)
                    if draft.trendEnabled {
                        NumberRow(title: "EMA", value: $draft.trendPeriod.asDouble, integer: true)
                        Picker("ТФ тренда", selection: $draft.trendTimeframe) {
                            ForEach(BotDraft.trendTimeframes, id: \.self) { Text(Labels.timeframe($0)).tag($0) }
                        }
                        .pickerStyle(.segmented)
                        Toggle("Быстрая EMA по направлению", isOn: $draft.trendFastEnabled)
                        if draft.trendFastEnabled {
                            NumberRow(title: "Быстрая EMA", value: $draft.trendFast.asDouble, integer: true)
                        }
                    }
                }
            }
        } header: {
            Text("Вход")
        } footer: {
            Text(signalNote)
        }
    }

    private var signalNote: String {
        guard draft.signalEnabled else { return "Без сигнала бот входит по кнопке «Войти» или по лимитной цене." }
        let tf = Labels.timeframe(draft.timeframe)
        let dir = draft.side == "LONG" ? "выше" : "ниже"
        let trend = draft.trendEnabled ? ", только когда цена \(dir) EMA\(draft.trendPeriod) на \(Labels.timeframe(draft.trendTimeframe))" : ""
        return switch draft.signalType {
        case .mrc: "Вход, когда закрытие \(tf) в полосе MRC \(draft.entryBand)\(trend)."
        case .supertrend: "Вход на развороте Supertrend \(draft.stPeriod)/\(draft.stMult.formatted()) на \(tf) в сторону сделки\(trend)."
        case .donchian: "Вход на пробое \(draft.donchianEntryDays)-дневного канала, проверка на закрытии \(tf)."
        }
    }
}
