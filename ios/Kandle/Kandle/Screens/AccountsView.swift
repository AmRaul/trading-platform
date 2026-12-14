import SwiftUI

/// Счета бирж (как Exchange Accounts на сайте): баланс, боты на счёте, предупреждения, проверка ключа.
/// Подключение новых ключей — пока на сайте.
struct AccountsView: View {
    @Environment(LiveUpdates.self) private var live

    @State private var accounts: [TradingAccount]?
    @State private var balances: [String: ExchangeAccount] = [:]   // из портфеля, по id «биржа-номер»
    @State private var bots: [Bot] = []
    @State private var error: String?

    private let exchanges = [("cryptorg", "Cryptorg"), ("bybit", "Bybit"), ("bitget", "Bitget")]

    var body: some View {
        NavigationStack {
            List {
                if let accounts {
                    ForEach(exchanges, id: \.0) { key, title in
                        let list = accounts.filter { $0.exchange == key }
                        Section {
                            if list.isEmpty {
                                Text("Нет подключённых счетов")
                                    .font(.subheadline)
                                    .foregroundStyle(.secondary)
                            }
                            ForEach(list) { account in
                                AccountRow(account: account,
                                           balance: balances[account.id],
                                           bots: bots.filter { $0.accountRef == account.id })
                            }
                        } header: {
                            Text(title)
                        }
                    }

                    Section {
                        Label("Подключить новый ключ можно на сайте: Exchange Accounts. Права — торговля и чтение, без вывода.",
                              systemImage: "info.circle")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .listSectionSpacing(.compact)
            .navigationTitle("Счета")
            .refreshable { await load() }
            .task { if accounts == nil { await load() } }
            .onChange(of: live.botsVersion) { Task { await load() } }
            .loadState(isLoading: accounts == nil && error == nil,
                       error: accounts == nil ? error : nil) { await load() }
        }
    }

    private func load() async {
        // три запроса параллельно: каждый `Task` стартует сразу, `.value` ждёт его результат
        let accountsReq = Task { () async throws -> [TradingAccount] in try await APIClient.shared.get("/api/terminal/accounts") }
        let portfolioReq = Task { () async throws -> Portfolio in try await APIClient.shared.get("/api/portfolio/exchanges") }
        let botsReq = Task { () async throws -> [Bot] in try await APIClient.shared.get("/api/bots/") }
        do {
            accounts = try await accountsReq.value
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        if let portfolio = try? await portfolioReq.value {
            balances = Dictionary(portfolio.accounts.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        }
        if let list = try? await botsReq.value { bots = list }
    }
}

private struct AccountRow: View {
    let account: TradingAccount
    let balance: ExchangeAccount?
    let bots: [Bot]

    @State private var checking = false
    @State private var checkResult: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Text(account.name)
                    .font(.subheadline.weight(.semibold))
                if account.testnet {
                    Text("testnet")
                        .font(.caption2.weight(.bold))
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .foregroundStyle(.orange)
                        .background(.orange.opacity(0.15), in: .capsule)
                }
                Spacer()
                statusIcon
            }

            MetricsGrid {
                Metric(title: "Баланс", value: balance?.balance?.equity?.usdt ?? "—")
                Metric(title: "Ботов", value: "\(bots.filter(\.is_active).count) из \(bots.count)")
                Metric(title: "В позиции", value: "\(bots.filter { $0.open_position != nil }.count)")
            }

            if let warning = account.warning ?? balance?.error ?? balance?.balance_error {
                Label(warning, systemImage: "exclamationmark.triangle")
                    .font(.caption)
                    .foregroundStyle(.orange)
            }

            if account.exchange == "cryptorg" {
                Button {
                    Task { await check() }
                } label: {
                    HStack(spacing: 6) {
                        if checking { ProgressView().controlSize(.small) }
                        Text(checking ? "Проверяю…" : "Проверить ключ")
                    }
                    .font(.footnote.weight(.medium))
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(checking)

                if let checkResult {
                    Text(checkResult)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .padding(.vertical, 4)
    }

    @ViewBuilder
    private var statusIcon: some View {
        if account.warning != nil || balance?.ok == false {
            Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.orange)
        } else if balance?.ok == true {
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        }
    }

    private func check() async {
        checking = true
        defer { checking = false }
        do {
            let result: AccountCheck = try await APIClient.shared.post("/api/accounts/\(account.account_id)/check")
            if result.ok {
                let positions = result.positions?.count ?? 0
                checkResult = "✓ Ключ работает" + (result.read_only == true ? " (только чтение)" : "")
                    + " · позиций на бирже: \(positions)"
            } else {
                checkResult = "✗ " + (result.error ?? "ключ не прошёл проверку")
            }
        } catch {
            checkResult = "✗ " + error.localizedDescription
        }
    }
}
