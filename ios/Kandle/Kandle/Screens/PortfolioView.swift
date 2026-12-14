import SwiftUI

struct PortfolioView: View {
    @Environment(Session.self) private var session
    @Environment(AppLock.self) private var lock
    @Environment(LiveUpdates.self) private var live

    @State private var portfolio: Portfolio?
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                if let portfolio {
                    Section {
                        TotalCard(summary: portfolio.summary,
                                  sources: MoneySource.from(portfolio.accounts))
                    }
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets())

                    ForEach(portfolio.accounts) { account in
                        AccountSection(account: account)
                    }

                    if !portfolio.paper.positions.isEmpty {
                        Section {
                            ForEach(portfolio.paper.positions) { PositionRow(position: $0) }
                        } header: {
                            HStack {
                                Text("Бумага (форвард-тест)")
                                Spacer()
                                Text(portfolio.paper.unrealized_pnl.signedUsdt)
                                    .foregroundStyle(portfolio.paper.unrealized_pnl.pnlColor)
                            }
                        } footer: {
                            Text("Без реальных денег, в капитал не входит.")
                        }
                    }
                }
            }
            .listSectionSpacing(.compact)
            .navigationTitle("Портфель")
            .toolbar {
                Menu {
                    Toggle(isOn: Bindable(lock).isEnabled) {
                        Label("\(lock.biometryName) при входе", systemImage: lock.biometryIcon)
                    }
                    Button("Выйти", systemImage: "rectangle.portrait.and.arrow.right", role: .destructive) {
                        Task { await session.logout() }
                    }
                } label: {
                    Image(systemName: "person.crop.circle")
                }
            }
            .refreshable { await load() }
            .onChange(of: live.botsVersion) { Task { await load() } }
            .task { if portfolio == nil { await load() } }
            .loadState(isLoading: portfolio == nil && error == nil,
                       error: portfolio == nil ? error : nil) { await load() }
        }
    }

    private func load() async {
        do {
            portfolio = try await APIClient.shared.get("/api/portfolio/exchanges")
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}

/// Откуда деньги: одна часть капитала — торговый счёт, Финансирование или Earn конкретной биржи.
private struct MoneySource: Identifiable {
    let id: String
    let account: String
    let place: String
    let amount: Double
    let color: Color

    static let palette: [Color] = [.accentColor, .cyan, .green, .orange, .purple, .pink, .yellow, .mint]

    static func from(_ accounts: [ExchangeAccount]) -> [MoneySource] {
        var parts: [(String, String, String, Double)] = []
        for account in accounts where account.ok {
            if let equity = account.balance?.equity, equity > 0 {
                parts.append(("\(account.id)-trade", account.name, "торговый счёт", equity))
            }
            for (key, wallet) in account.wallets where wallet.ok && wallet.usd_total > 0 {
                parts.append(("\(account.id)-\(key)", account.name, wallet.title, wallet.usd_total))
            }
        }
        return parts.sorted { $0.3 > $1.3 }.enumerated().map { i, p in
            MoneySource(id: p.0, account: p.1, place: p.2, amount: p.3, color: palette[i % palette.count])
        }
    }
}

/// Большая карточка сверху: весь капитал, из чего он состоит, нереализованный PnL.
private struct TotalCard: View {
    let summary: Portfolio.Summary
    let sources: [MoneySource]

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Капитал")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                HeroNumber(text: summary.total_usdt.usdt)
            }

            HStack(spacing: 24) {
                Metric(title: "Нереализ. PnL", value: summary.unrealized_pnl.signedUsdt,
                       color: summary.unrealized_pnl.pnlColor)
                Metric(title: "Позиций", value: "\(summary.open_positions)")
            }

            if summary.total_usdt > 0, !sources.isEmpty {
                // полоса: каждая часть капитала — своим цветом, ширина пропорциональна сумме
                GeometryReader { geo in
                    HStack(spacing: 2) {
                        ForEach(sources) { source in
                            source.color
                                .frame(width: max(2, geo.size.width * source.amount / summary.total_usdt))
                        }
                    }
                }
                .frame(height: 8)
                .clipShape(.capsule)

                VStack(spacing: 8) {
                    ForEach(sources) { source in
                        HStack(spacing: 8) {
                            Circle()
                                .fill(source.color)
                                .frame(width: 8, height: 8)
                            Text(source.account)
                                .font(.subheadline)
                            Text(source.place)
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                            Spacer()
                            Text(source.amount.usdt)
                                .font(.subheadline.weight(.medium))
                                .monospacedDigit()
                            Text((source.amount / summary.total_usdt).formatted(.percent.precision(.fractionLength(0))))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .monospacedDigit()
                                .frame(width: 36, alignment: .trailing)
                        }
                    }
                }
            }
        }
        .card()
        .padding(.vertical, 4)
    }
}

/// Секция одного счёта биржи: торговый баланс, Финансирование, Earn, позиции.
private struct AccountSection: View {
    let account: ExchangeAccount

    var body: some View {
        Section {
            if let error = account.error {
                Label(error, systemImage: "exclamationmark.triangle")
                    .font(.footnote)
                    .foregroundStyle(.orange)
            } else {
                // торговый счёт
                if let balance = account.balance {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            Label("Торговый счёт", systemImage: "chart.line.uptrend.xyaxis")
                            Spacer()
                            if let equity = balance.equity {
                                Text(equity.usdt)
                                    .fontWeight(.semibold)
                                    .monospacedDigit()
                            }
                        }
                        HStack(spacing: 20) {
                            if let available = balance.available {
                                Metric(title: "Свободно", value: available.usdt)
                            }
                            if let margin = balance.margin, margin > 0 {
                                Metric(title: "В позициях", value: margin.usdt)
                            }
                            if let upl = balance.unrealized_pnl, upl != 0 {
                                Metric(title: "Нереализ.", value: upl.signedUsdt, color: upl.pnlColor)
                            }
                        }
                    }
                    .padding(.vertical, 4)
                } else if let error = account.balance_error {
                    Label("Баланс: \(error)", systemImage: "exclamationmark.triangle")
                        .font(.footnote)
                        .foregroundStyle(.orange)
                }

                // Финансирование и Earn — раскрываются до списка монет
                ForEach(account.wallets, id: \.key) { item in
                    WalletRow(key: item.key, wallet: item.wallet)
                }

                // позиции
                ForEach(account.positions) { PositionRow(position: $0) }
            }
        } header: {
            HStack {
                Text(account.name)
                ExchangeBadge(exchange: account.kind)
            }
        }
    }
}

private struct WalletRow: View {
    let key: String
    let wallet: ExchangeAccount.Wallet

    var body: some View {
        if !wallet.ok {
            Label("\(wallet.title): \(wallet.error ?? "недоступно")", systemImage: "lock")
                .font(.footnote)
                .foregroundStyle(.secondary)
        } else if !wallet.coins.isEmpty {
            DisclosureGroup {
                ForEach(wallet.coins) { coin in
                    HStack {
                        Text(coin.coin)
                            .font(.subheadline.weight(.medium))
                        Text(coin.amount.formatted(.number.precision(.significantDigits(1...6))))
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .monospacedDigit()
                        Spacer()
                        Text(coin.usd?.usdt ?? "нет цены")
                            .font(.subheadline)
                            .foregroundStyle(coin.usd == nil ? .secondary : .primary)
                            .monospacedDigit()
                    }
                }
            } label: {
                HStack {
                    Label(wallet.title, systemImage: key == "earn" ? "leaf" : "banknote")
                    Spacer()
                    Text(wallet.usd_total.usdt)
                        .fontWeight(.semibold)
                        .monospacedDigit()
                }
            }
        }
    }
}

/// Строка позиции: монета, сторона, бот; справа PnL.
struct PositionRow: View {
    let position: PortfolioPosition

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(position.symbol)
                        .font(.headline)
                    SideBadge(side: position.side)
                }
                if let bot = position.bot {
                    Label(bot.name, systemImage: "cpu")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    Label("вручную", systemImage: "hand.raised")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 4) {
                if let pnl = position.unrealized_pnl {
                    Text(pnl.signedUsdt)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(pnl.pnlColor)
                        .monospacedDigit()
                }
                if let mark = position.mark_price ?? position.avg_price {
                    Text(mark.price)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                }
            }
        }
    }
}
