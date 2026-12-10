# Исследовательский движок kandle

Что здесь:
- `research_api.py` — HTTP API журнала гипотез (`/api/research/bases|run|status|result`, `/health`).
  К нему ходит только бэкенд (`backend/app/api/routes/research.py`), правила журнала — там же;
  снаружи сервис закрыт. Задачи по очереди (`backtest_queue.py`, `BACKTEST_MAX_PARALLEL`, по умолчанию 1).
- `hypothesis_runner.py` — вариация готовой стратегии против базы на тех же данных: белый список параметров,
  комиссия и funding всегда, обучающий период 2021-01 → 2024-07, отложенный — один раз после решения.
- `research/` — движки стратегий (шорт альтов, MRC DCA, Donchian, тренд-лонг) и исследовательские скрипты;
  у шорта и тренда — `PositionCalculator` бота из `backend/app/domain/trading`.
- `indicators.py` — индикаторы для движков (MRC, EMA, RSI, ATR).
- `data/` — история свечей (том, в git не хранится), `results/` — итоги гипотез и кэш базовых прогонов.

Образ собирается из корня репозитория (`Dockerfile.web` + `Dockerfile.web.dockerignore`).

Тесты: `pytest test_research_api.py test_backtest_queue.py test_indicators.py`.

Исследовательские скрипты запускаются в том же образе:
```bash
docker run --rm -v "$PWD":/w -w /w/services/backtester \
  -e PYTHONPATH=/w/backend:/w/services/backtester:/w/services/backtester/research \
  dashboardtrendstrategy-backtester-web python research/<script>.py
```
