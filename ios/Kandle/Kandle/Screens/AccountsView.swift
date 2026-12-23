import SwiftUI

/// Счета бирж (как Exchange Accounts на сайте): баланс, боты на счёте, предупреждения, проверка ключа.
/// Подключение новых ключей — пока на сайте.
struct AccountsView: View {
    @Environment(DataStore.self) private var store

    private let exchanges = [("cryptorg", "Cryptorg"), ("bybit", "Bybit"), ("bitget", "Bitget")]

    var body: some View {
        NavigationStack {
            List {
                if let accounts = store.accounts {
                    let bots = store.bots ?? []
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
                                           balance: store.portfolio?.accounts.first { $0.id == account.id },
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
            .task { if store.accounts == nil { await load() } }
            .loadState(isLoading: store.accounts == nil && store.accountsError == nil,
                       error: store.accounts == nil ? store.accountsError : nil) { await load() }
        }
    }

    /// Счета, балансы (из портфеля) и боты — параллельно, в общее хранилище.
    private func load() async {
        let portfolio = Task { await store.loadPortfolio() }
        let bots = Task { await store.loadBots() }
        await store.loadAccounts(force: true)
        await portfolio.value
        await bots.value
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
                        .foregroundStyle(.warning)
                        .background(Color.warning.opacity(0.15), in: .capsule)
                }
                Spacer()
                statusIcon
            }

            MetricsGrid {
                Metric(title: "Баланс", value: balance?.balance?.equity?.usdt ?? "—")
                Metric(title: "Ботов", value: "\(bots.filter(\.isRunning).count) из \(bots.count)")
                Metric(title: "В позиции", value: "\(bots.filter { $0.open_position != nil }.count)")
            }

            if let warning = account.warning ?? balance?.error ?? balance?.balance_error {
                Label(warning, systemImage: "exclamationmark.triangle")
                    .font(.caption)
                    .foregroundStyle(.warning)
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
            Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.warning)
        } else if balance?.ok == true {
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.profit)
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
