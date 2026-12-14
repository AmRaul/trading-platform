import Foundation

// Тесты черновика бота (Models/BotDraft.swift) — самого рискованного места приложения:
// он собирает настройки, с которыми бот будет торговать реальными деньгами.
// Запуск: ios/Kandle/ModelTests/run.sh — собирается и работает на Mac, без симулятора.

var failures = 0
func check(_ ok: Bool, _ what: String, line: Int = #line) {
    if ok { print("  ✓ \(what)") } else { failures += 1; print("  ✗ \(what) (строка \(line))") }
}

/// Бот, как его отдаёт сервер: config — полный model_dump StrategyConfig плюс поле, о котором приложение не знает.
let serverBot = """
{"id": 42, "name": "Шорт альтов · ST 15m · SOLUSDT", "symbol": "SOLUSDT", "side": "SHORT", "exchange": "cryptorg",
 "account_id": 3, "bybit_account_id": null, "exchange_account_id": null, "forward_test": "short_alts",
 "config": {"bot_type": "pyramiding", "order_count": 3, "entry_size_usdt": 25.0, "step_percent": 2.5, "leverage": 5,
  "pyramiding_multiplier": 1.0, "sl_after_order3": 2.0, "sl_breakeven_on_order2": true, "sl_breakeven_plus": 0.3,
  "dca_multiplier": 1.0, "dca_multiplier_price": 1.0, "sl_initial": 3.5, "use_trailing": true, "trailing_percent": 2.2,
  "tp_percent": 100.0, "cycle": false, "phase2_after_steps": 3, "add_stop_steps": 1.0, "time_stop_minutes": 240,
  "max_rearms": 1, "order_trigger_buffer_pct": 0.07, "future_field": "keep me",
  "entry_signal": {"type": "supertrend", "timeframe": "15", "st_period": 10, "st_mult": 3.0, "mrc_length": 200,
   "mrc_inner_mult": 1.0, "mrc_outer_mult": 2.415, "mrc_gradsize": 0.5, "mrc_source": "hlc3", "entry_band": 2,
   "trend_ema_period": 50, "trend_ema_fast": null, "trend_timeframe": "240", "donchian_entry_days": 20,
   "donchian_exit_days": 10, "donchian_exit_mode": "channel", "exit_ema_period": 20, "atr_stop_mult": null,
   "atr_period": 14, "risk_per_trade_usdt": null}}}
"""
let template = try! JSONDecoder().decode(TemplateBot.self, from: Data(serverBot.utf8))

print("Шаблон → новый бот")
var draft = BotDraft(template: template)
draft.symbol = "AVAXUSDT"
draft.autoName()
let body = draft.payload
check(body.name == "Шорт альтов · ST 15m · AVAXUSDT", "имя: стратегия · новая монета")
check(body.symbol == "AVAXUSDT" && body.side == "SHORT" && body.exchange == "cryptorg", "монета, сторона, биржа")
check(body.account_id == 3 && body.bybit_account_id == nil && body.exchange_account_id == nil, "счёт шаблона, только Cryptorg")
check(body.config == template.config, "настройки — точная копия шаблона, включая неизвестные поля")
check(body.config["future_field"]?.string == "keep me", "поле, о котором приложение не знает, не потеряно")

print("Правка в форме меняет только своё поле")
draft.leverage = 7
draft.slEnabled = false
var expected = template.config
expected["leverage"] = .number(7)
expected["sl_initial"] = .null
check(draft.payload.config == expected, "плечо 7 и стоп выключен, остальное как было")

print("Числа для сервера")
let json = String(decoding: try! JSONEncoder().encode(draft.payload), as: UTF8.self)
check(json.contains("\"leverage\":7") && !json.contains("\"leverage\":7.0"), "целые без .0 (pydantic int)")
check(json.contains("\"trailing_percent\":2.2"), "дробные как есть")
check(!json.contains("forward_test"), "форвард-тест не копируется")

print("Проверки как на сервере")
var empty = BotDraft()
check(empty.problems.contains("Выбери монету"), "без монеты нельзя")
empty.symbol = "BTCUSDT"; empty.autoName()
check(empty.problems.isEmpty, "бумажный бот с настройками по умолчанию — можно")
empty.entrySize = 5
check(empty.problems.contains { $0.hasPrefix("Вход") }, "вход меньше 10 USDT нельзя")
empty.entrySize = 10
empty.exchange = .bybit
check(empty.problems.contains { $0.hasPrefix("Выбери счёт") }, "Bybit без счёта нельзя")
empty.accountId = 1
check(empty.problems.isEmpty && empty.payload.bybit_account_id == 1 && empty.payload.account_id == nil,
      "Bybit со счётом — счёт уходит в bybit_account_id")

print("Straddle")
var straddle = BotDraft(template: template)
straddle.symbol = "ETHUSDT"
straddle.setType(.straddle)
check(straddle.payload.side == "NEUTRAL", "сторона NEUTRAL")
check(straddle.payload.config["entry_signal"] == .null, "без сигнала входа")
straddle.setType(.pyramiding)
check(straddle.payload.side == "LONG", "обратно в пирамидинг — LONG")

print("Итог риска")
var risk = BotDraft()
risk.entrySize = 10; risk.orderCount = 4; risk.pyramidingMultiplier = 1.5; risk.leverage = 10
check(risk.orderSizes == [10, 15, 22.5, 33.75], "ордера пирамидинга ×1.5")
check(risk.maxPosition == 81.25 && abs(risk.maxMargin - 8.125) < 1e-9, "максимум позиции и маржа")
risk.slInitial = 5
check(risk.firstStopLoss == 0.5, "убыток на стопе 1-го ордера")
risk.botType = .dca; risk.stepPercent = 2; risk.dcaMultiplierPrice = 2
check(risk.dcaDepthPercent == 2 + 4 + 8, "глубина сетки DCA: шаги растут ×2")

print(failures == 0 ? "\nВсе проверки прошли" : "\nНе прошло: \(failures)")
exit(failures == 0 ? 0 : 1)
