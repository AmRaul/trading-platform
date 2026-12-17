import SwiftUI

/// Начало создания бота: на основе своей стратегии (самое частое — добавить монету в группу)
/// или с нуля. Открывается шторкой из списка ботов.
struct NewBotView: View {
    /// Бот создан — список закрывает шторку и открывает его экран.
    let onCreated: (Bot) -> Void
    /// Из терминала: его монета и счёт. Счёт берёт только «С нуля» — у стратегии своя биржа.
    var symbol: String? = nil
    var account: TradingAccount? = nil

    @Environment(\.dismiss) private var dismiss
    @Environment(DataStore.self) private var store
    @State private var search = ""

    var body: some View {
        NavigationStack {
            List {
                Section {
                    NavigationLink {
                        BotFormView(draft: blankDraft, onCreated: onCreated)
                    } label: {
                        Label {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("С нуля").font(.subheadline.weight(.semibold))
                                Text("Все настройки вручную").font(.caption).foregroundStyle(.secondary)
                            }
                        } icon: {
                            Image(systemName: "square.and.pencil")
                        }
                    }
                }

                if store.bots != nil {
                    Section {
                        ForEach(templates(store.templates)) { t in
                            NavigationLink {
                                BotFormView(draft: withSymbol(BotDraft(template: t.bot)), onCreated: onCreated)
                            } label: {
                                TemplateRow(template: t)
                            }
                        }
                    } header: {
                        Text("На основе стратегии")
                    } footer: {
                        Text("Настройки копируются целиком, остаётся выбрать монету. Форвард-тест не копируется: новый бот в него не входит.")
                    }
                }
            }
            .navigationTitle("Новый бот")
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $search, prompt: "Стратегия")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Отмена") { dismiss() }
                }
            }
            .task { await store.loadBots() }    // свежий список: шаблон — последний бот стратегии
            .loadState(isLoading: store.bots == nil && store.botsError == nil,
                       error: store.bots == nil ? store.botsError : nil) { await store.loadBots() }
        }
    }

    private var blankDraft: BotDraft {
        var d = BotDraft()
        if let account, let ex = BotDraft.Exchange(rawValue: account.exchange) {
            d.exchange = ex
            d.accountId = account.account_id
        }
        return withSymbol(d)
    }

    private func withSymbol(_ draft: BotDraft) -> BotDraft {
        guard let symbol else { return draft }
        var d = draft
        d.symbol = symbol
        d.autoName()
        return d
    }

    /// Одна строка на стратегию и биржу; шаблон — самый свежий бот группы.
    private func templates(_ bots: [TemplateBot]) -> [Template] {
        var order: [String] = []
        var groups: [String: [TemplateBot]] = [:]
        for b in bots {
            let key = "\(b.strategy)|\(b.exchange)"
            if groups[key] == nil { order.append(key) }
            groups[key, default: []].append(b)
        }
        let q = search.trimmingCharacters(in: .whitespaces).lowercased()
        return order.compactMap { key in
            guard let list = groups[key], let newest = list.max(by: { $0.id < $1.id }) else { return nil }
            return Template(bot: newest, count: list.count)
        }
        .filter { q.isEmpty || $0.bot.strategy.lowercased().contains(q) }
        .sorted { $0.count > $1.count }
    }
}

struct Template: Identifiable {
    let bot: TemplateBot
    let count: Int
    var id: String { "\(bot.strategy)|\(bot.exchange)" }
}

private struct TemplateRow: View {
    let template: Template

    var body: some View {
        let bot = template.bot
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text(bot.strategy)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(1)
                ExchangeBadge(exchange: bot.exchange)
            }
            HStack(spacing: 6) {
                if bot.side != "NEUTRAL" { SideBadge(side: bot.side) }
                Text(Self.summary(bot.config))
                    .lineLimit(1)
                Spacer()
                Text("\(template.count) \(template.count == 1 ? "бот" : "ботов")")
                    .foregroundStyle(.tertiary)
            }
            .font(.caption)
            .foregroundStyle(.secondary)
        }
    }

    /// «Пирамидинг · Supertrend 15м · ×10 · 3 орд.»
    static func summary(_ c: [String: JSONValue]) -> String {
        var parts = [Labels.botType(c["bot_type"]?.string)]
        if let s = c["entry_signal"]?.object {
            let type = (BotDraft.SignalType(rawValue: s["type"]?.string ?? "mrc") ?? .mrc).title
            parts.append("\(type) \(Labels.timeframe(s["timeframe"]?.string ?? "15"))")
        }
        if let lev = c["leverage"]?.int { parts.append("×\(lev)") }
        if let n = c["order_count"]?.int { parts.append("\(n) орд.") }
        return parts.joined(separator: " · ")
    }
}
