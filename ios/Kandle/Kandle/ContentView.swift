import SwiftUI

/// Корневой экран: показывает вход или приложение в зависимости от сессии.
struct ContentView: View {
    @Environment(Session.self) private var session

    var body: some View {
        switch session.state {
        case .checking:
            ProgressView()
        case .loggedOut:
            LoginView()
        case .loggedIn:
            MainView()
        }
    }
}

#Preview("Вход") {
    ContentView()
        .environment(Session(state: .loggedOut))
}

#Preview("После входа") {
    ContentView()
        .environment(Session(state: .loggedIn))
        .environment(AppLock())
        .environment(LiveUpdates())
        .environment(DataStore())
        .environment(TerminalStore())
}
