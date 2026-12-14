import SwiftUI

/// Начало создания бота: на основе своей стратегии (самое частое — добавить монету в группу)
/// или с нуля. Открывается шторкой из списка ботов.
struct NewBotView: View {
    /// Бот создан — список закрывает шторку и открывает его экран.
    let onCreated: (Bot) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var bots: [TemplateBot]?
    @State private var error: String?
    @State private var search = ""

    var body: some View {
        NavigationStack {
            List {
                Section {
                    NavigationLink {
                        BotFormView(draft: BotDraft(), existing: bots ?? [], onCreated: onCreated)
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

                if let bots {
                    Section {
                        ForEach(templates(bots)) { t in
                            NavigationLink {
                                BotFormView(draft: BotDraft(template: t.bot), existing: bots, onCreated: onCreated)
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
            .task { if bots == nil { await load() } }
            .loadState(isLoading: bots == nil && error == nil, error: bots == nil ? error : nil) { await load() }
        }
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

    private func load() async {
        do {
            bots = try await APIClient.shared.get("/api/bots/")
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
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
