#!/bin/sh
# Тесты моделей на Mac: собираем модели вместе с тестами в обычную программу и запускаем.
# Без Xcode-симулятора — быстро и не нагружает ноутбук.
set -e
cd "$(dirname "$0")/.."
out="${TMPDIR:-/tmp}/kandle-model-tests"
swiftc -O -o "$out" Kandle/Models/BotDraft.swift Kandle/Models/TerminalModels.swift Kandle/API/JSONValue.swift Kandle/API/MarketFeed.swift ModelTests/main.swift
"$out"
