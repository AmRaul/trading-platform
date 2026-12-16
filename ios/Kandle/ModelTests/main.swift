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

print("\nТерминал: ответ /state")
// как отдаёт сервер: позиция ручная (плечо строкой) и позиция бота (плечо числом — так бывает у ccxt)
let stateJSON = """
{"account": {"id": 2, "name": "осн", "exchange": "bybit", "testnet": false},
 "balance": {"equity": 1012.5, "wallet": 1000, "available": 900.1, "unrealized_pnl": 12.5, "margin": 100},
 "balance_error": null,
 "positions": [
  {"symbol": "SOLUSDT", "side": "LONG", "size": 0.5, "avg_price": 180, "mark_price": 189, "value_usdt": 94.5,
   "unrealized_pnl": 4.5, "leverage": "5", "liq_price": null, "stop_loss": 175, "take_profit": null,
   "opened_at_ms": 1765700000000, "bot": null},
  {"symbol": "ARBUSDT", "side": "SHORT", "size": 100, "avg_price": 0.5, "mark_price": 0.45, "value_usdt": 45,
   "unrealized_pnl": 5, "leverage": 3, "liq_price": 0.9, "stop_loss": null, "take_profit": null,
   "opened_at_ms": null, "bot": {"bot_id": 42, "name": "Шорт альтов"}}],
 "orders": [
  {"order_id": "a1", "client_id": null, "symbol": "SOLUSDT", "side": "Sell", "position_side": "LONG", "type": "limit",
   "price": 200, "qty": 0.5, "filled_qty": 0, "trigger_price": null, "reduce_only": true, "kind": null,
   "stop_loss": null, "take_profit": null, "status": "New", "created_ms": 1765700000000},
  {"order_id": "a2", "client_id": null, "symbol": "SOLUSDT", "side": "Sell", "position_side": "LONG", "type": "market",
   "price": 0, "qty": 0.5, "filled_qty": 0, "trigger_price": 175, "reduce_only": true, "kind": "StopLoss",
   "stop_loss": null, "take_profit": null, "status": "Untriggered", "created_ms": null}],
 "orders_error": null, "bot_managed": [{"symbol": "ARBUSDT", "side": "SHORT", "bot_id": 42, "name": "Шорт альтов"}]}
"""
let state = try! JSONDecoder().decode(TerminalState.self, from: Data(stateJSON.utf8))
check(state.positions.count == 2 && state.orders.count == 2, "позиции и ордера разобраны")
check(state.positions[0].leverage == "5" && state.positions[1].leverage == "3", "плечо и строкой, и числом")
check(state.positions[0].bot == nil && state.positions[1].bot?.bot_id == 42, "позиция бота помечена")
check(abs(state.positions[0].movePercent - 5) < 1e-9 && abs(state.positions[1].movePercent - 10) < 1e-9,
      "движение в % — со знаком стороны")
check(state.orders[0].title == "Закрытие · Лимит" && state.orders[1].title == "Стоп-лосс", "названия ордеров")

print("\nТерминал: SL/TP как на сервере")
check(StopsRule.errors(isLong: true, mark: 100, stopLoss: 95, takeProfit: 110).isEmpty, "лонг: стоп ниже, тейк выше — ок")
check(StopsRule.errors(isLong: true, mark: 100, stopLoss: 101, takeProfit: nil).count == 1, "лонг: стоп выше цены — ошибка")
check(StopsRule.errors(isLong: false, mark: 100, stopLoss: 99, takeProfit: 101).count == 2, "шорт: всё наоборот")
check(StopsRule.errors(isLong: true, mark: 100, stopLoss: nil, takeProfit: nil).isEmpty, "пустые поля — без ошибок")
check(StopsRule.pnl(isLong: true, size: 0.5, avg: 180, at: 175) == -2.5, "лонг на стопе: 0.5 × (175 − 180)")
check(abs(StopsRule.pnl(isLong: false, size: 100, avg: 0.5, at: 0.4) - 10) < 1e-9, "шорт на тейке: прибыль")

print("\nТерминал: тела запросов")
let closeBody = String(data: try! JSONEncoder().encode(TerminalBody.Close(symbol: "SOLUSDT", side: "LONG", fraction: 0.5, price: nil)), encoding: .utf8)!
check(closeBody.contains("\"fraction\":0.5") && !closeBody.contains("price"), "закрытие по рынку — без цены")
let stopsBody = String(data: try! JSONEncoder().encode(TerminalBody.Stops(symbol: "SOLUSDT", side: "LONG", stop_loss: 0, take_profit: nil)), encoding: .utf8)!
check(stopsBody.contains("\"stop_loss\":0") && !stopsBody.contains("take_profit"), "снять стоп = 0, тейк не трогаем")

print("\nТерминал: форма ордера (как validate_order на сервере)")
check(state.bot(managing: "ARBUSDT", side: "SHORT")?.bot_id == 42 && state.bot(managing: "ARBUSDT", side: "LONG") == nil,
      "сторона, которую ведёт бот, видна до отправки")
var order = OrderDraft()
check(order.problems(last: 100).contains("Укажите сумму"), "без суммы не отправить")
order.amount = 100; order.leverage = 5
check(order.problems(last: 100).isEmpty, "рыночный лонг на 100 $ — ок")
check(order.problems(last: nil).contains("Нет цены монеты — подождите"), "без цены не отправить")
check(order.margin == 20 && order.quantity(last: 100) == 1, "маржа = сумма / плечо, количество = сумма / цена")
order.leverage = 21
check(!order.problems(last: 100).isEmpty, "плечо больше 20 — ошибка")
order.leverage = 5
order.isLimit = true
check(order.problems(last: 100).contains("Укажите цену лимитного ордера"), "лимит без цены — ошибка")
order.priceText = "160"
check(order.problems(last: 100).contains("Цена дальше 50% от рынка — проверьте цену"), "лимит дальше 50% — опечатка")
order.priceText = "90,5"
check(order.problems(last: 100).isEmpty && order.limitPrice.value == 90.5, "запятая в цене понимается")
order.withStops = true; order.slText = "92"
check(order.problems(last: 100).first == "Стоп лонга должен быть ниже цены ордера", "у лимита стоп сверяется с ценой ордера")
order.slText = "85"; order.tpText = "abc"
check(order.problems(last: 100) == ["Тейк: нужно число больше нуля"], "тейк не число — ошибка")
order.tpText = ""
check(abs((order.result(at: 85, last: 100) ?? 0) - 100 * (85 - 90.5) / 90.5) < 1e-9, "убыток на стопе от цены входа")
order.withStops = false; order.slText = "99999"
check(order.problems(last: 100).isEmpty, "выключенные TP/SL не мешают")
check(OrderDraft.amount(percent: 0.5, available: 333.333, leverage: 3) == 499.99, "50% доступного × плечо, вниз до цента")
check(OrderDraft().warnings(available: 10).isEmpty, "пустая форма без предупреждений")
var big = OrderDraft(); big.amount = 1000; big.leverage = 2
check(big.warnings(available: 100).count == 1, "маржа больше доступного — предупреждение")

let marketBody = String(data: try! JSONEncoder().encode(OrderDraft(amount: 25.555, leverage: 3).body(symbol: "SOLUSDT", clientId: "id-1")), encoding: .utf8)!
check(marketBody.contains("\"order_type\":\"market\"") && !marketBody.contains("price") && marketBody.contains("\"amount_usdt\":25.55")
      && marketBody.contains("\"client_id\":\"id-1\"") && marketBody.contains("\"side\":\"LONG\""),
      "рыночный ордер: без цены, сумма до цента, client_id на месте")
let limitBody = order.body(symbol: "SOLUSDT", clientId: "x")
check(limitBody.price == 90.5 && limitBody.stop_loss == nil, "лимит: цена есть, выключенные SL/TP не уходят")

print("\nТерминал: поток рынка и стакан")
let bybitFeed = MarketFeed()
bybitFeed.start(symbol: "BTCUSDT", source: "bybit"); bybitFeed.stop()   // только чтобы задать биржу и монету
bybitFeed.handle(#"{"topic":"orderbook.200.BTCUSDT","type":"snapshot","ts":1,"data":{"s":"BTCUSDT","b":[["100.1","2"],["100.0","3"]],"a":[["100.2","1"],["100.3","4"]]}}"#)
bybitFeed.handle(#"{"topic":"orderbook.200.BTCUSDT","type":"delta","ts":2,"data":{"s":"BTCUSDT","b":[["100.1","0"],["99.9","5"]],"a":[["100.2","1.5"]]}}"#)
bybitFeed.handle(#"{"topic":"tickers.BTCUSDT","type":"snapshot","data":{"lastPrice":"100.15","price24hPcnt":"-0.0214"}}"#)
bybitFeed.handle(#"{"topic":"tickers.BTCUSDT","type":"delta","data":{"price24hPcnt":"-0.0200"}}"#)
bybitFeed.handle(#"{"success":true,"op":"pong"}"#)
bybitFeed.publish()
check(bybitFeed.bids.map(\.price) == [100.0, 99.9] && bybitFeed.asks.first == .init(price: 100.2, size: 1.5),
      "Bybit: снимок + изменения, объём 0 убирает уровень")
check(bybitFeed.last == 100.15 && abs((bybitFeed.changePercent ?? 0) + 2.0) < 1e-9,
      "Bybit: цена держится, когда в изменении её нет")

let bitgetFeed = MarketFeed()
bitgetFeed.start(symbol: "BTCUSDT", source: "bitget"); bitgetFeed.stop()
bitgetFeed.handle(#"{"action":"snapshot","arg":{"instType":"USDT-FUTURES","channel":"books","instId":"BTCUSDT"},"data":[{"bids":[["60.25","1"]],"asks":[["60.3","2"]],"ts":"1"}]}"#)
bitgetFeed.handle(#"{"action":"update","arg":{"instType":"USDT-FUTURES","channel":"books","instId":"BTCUSDT"},"data":[{"bids":[["60.250","4"]],"asks":[],"ts":"2"}]}"#)
bitgetFeed.handle(#"{"action":"snapshot","arg":{"instType":"USDT-FUTURES","channel":"ticker","instId":"BTCUSDT"},"data":[{"lastPr":"60.27","change24h":"0.015"}]}"#)
bitgetFeed.handle("pong")
bitgetFeed.publish()
check(bitgetFeed.bids == [.init(price: 60.25, size: 4)], "Bitget: «60.25» и «60.250» — один уровень")
check(bitgetFeed.last == 60.27 && abs((bitgetFeed.changePercent ?? 0) - 1.5) < 1e-9, "Bitget: цена и изменение за сутки")

check(BookGrouping.steps(for: 46868) == [1, 10, 100], "шаги группировки BTC")
check(BookGrouping.steps(for: 187.4).map { ($0 * 1000).rounded() } == [10, 100, 1000], "шаги группировки SOL: 0.01, 0.1, 1")
let grouped = BookGrouping.group([.init(price: 100.9, size: 1), .init(price: 100.1, size: 2), .init(price: 99.5, size: 3)], step: 1, isBid: true)
check(grouped == [.init(price: 100, size: 3), .init(price: 99, size: 3)], "покупки группируются вниз")
let groupedAsks = BookGrouping.group([.init(price: 100.1, size: 1), .init(price: 100.9, size: 2), .init(price: 101.5, size: 3)], step: 1, isBid: false)
check(groupedAsks == [.init(price: 101, size: 3), .init(price: 102, size: 3)], "продажи группируются вверх")

print("\nТерминал: живая свеча графика")
let klineFeed = MarketFeed()
klineFeed.start(symbol: "BTCUSDT", source: "bybit", timeframe: "15"); klineFeed.stop()
klineFeed.handle(#"{"topic":"kline.15.BTCUSDT","type":"snapshot","data":[{"start":1765700100000,"end":1765700999999,"interval":"15","open":"100","close":"101.5","high":"102","low":"99.5","volume":"10","confirm":false}]}"#)
klineFeed.publish()
check(klineFeed.bar == .init(time: 1765700100, open: 100, high: 102, low: 99.5, close: 101.5, volume: 10), "Bybit: свеча из kline с объёмом")
let candleFeed = MarketFeed()
candleFeed.start(symbol: "BTCUSDT", source: "bitget", timeframe: "60"); candleFeed.stop()
candleFeed.handle(#"{"action":"snapshot","arg":{"instType":"USDT-FUTURES","channel":"candle1H","instId":"BTCUSDT"},"data":[["1765699200000","98","99","97","98.5","5","1","1"],["1765702800000","98.5","100","98","99.9","3","1","1"]]}"#)
candleFeed.publish()
check(candleFeed.bar?.time == 1765702800 && candleFeed.bar?.close == 99.9, "Bitget: из снимка — последняя свеча")
check(candleFeed.bar?.volume == 3, "Bitget: объём свечи — [5]")

print("\nТерминал: журнал и история")
let journalJSON = """
[{"id": 2, "time": "2026-12-14T10:00:00.123456+00:00", "exchange": "bybit", "account_id": 2, "account_name": "осн",
  "action": "close", "symbol": "SOLUSDT", "side": "LONG", "order_type": "market", "amount_usdt": null, "price": null,
  "leverage": null, "stop_loss": null, "take_profit": null, "fraction": 0.5, "order_id": null, "success": true, "error": null, "qty": null},
 {"id": 1, "time": "2026-12-14T09:00:00", "exchange": "bybit", "account_id": 2, "account_name": "осн",
  "action": "place", "symbol": "SOLUSDT", "side": "LONG", "order_type": "limit", "amount_usdt": 100, "price": 180,
  "leverage": 5, "stop_loss": 170, "take_profit": null, "fraction": null, "order_id": "x", "success": false,
  "error": "insufficient balance", "qty": null}]
"""
let journal = try! JSONDecoder().decode([JournalEntry].self, from: Data(journalJSON.utf8))
check(journal[0].title == "Закрытие 50%" && journal[1].title == "Ордер лимит · 100.00 $ ×5", "подписи действий")
check(journal[0].date != nil && journal[1].date?.timeIntervalSince1970 == 1797238800, "время с долями секунды и без пояса (UTC)")
let historyJSON = """
{"days": 7, "closed": [{"symbol": "SOLUSDT", "side": "LONG", "qty": 1, "entry_price": 180, "exit_price": 190,
 "value_usdt": 180, "pnl": 10, "leverage": "5", "closed_at_ms": 1797238800000}], "total_pnl": 10, "wins": 1, "count": 1}
"""
let hist = try! JSONDecoder().decode(TerminalHistory.self, from: Data(historyJSON.utf8))
check(hist.closed.first?.pnl == 10 && hist.wins == 1, "история сделок разобрана")

print(failures == 0 ? "\nВсе проверки прошли" : "\nНе прошло: \(failures)")
exit(failures == 0 ? 0 : 1)
