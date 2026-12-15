import SwiftUI

/// Главный экран после входа: вкладки снизу.
struct MainView: View {
    var body: some View {
        TabView {
            Tab("Портфель", systemImage: "chart.pie") {
                PortfolioView()
            }
            Tab("Боты", systemImage: "cpu") {
                BotsView()
            }
            Tab("Торговля", systemImage: "arrow.left.arrow.right") {
                TerminalView()
            }
            Tab("Сделки", systemImage: "list.bullet.rectangle") {
                TradesView()
            }
            Tab("Счета", systemImage: "building.columns") {
                AccountsView()
            }
        }
    }
}

#Preview {
    MainView()
        .environment(Session(state: .loggedIn))
        .environment(AppLock())
        .environment(LiveUpdates())
        .environment(DataStore())
        .environment(TerminalStore())
        .preferredColorScheme(.dark)
}
