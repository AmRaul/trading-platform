import Foundation
import Observation

/// Состояние входа на всё приложение. `@Observable` — экраны сами перерисуются,
/// когда меняется `state`.
@Observable
final class Session {
    enum State {
        case checking   // при запуске пробуем восстановить сессию по cookie
        case loggedOut
        case loggedIn
    }

    var state: State
    private let api = APIClient.shared

    /// В превью Xcode `restore()` не вызывается — там передаём нужное состояние сразу.
    init(state: State = .checking) {
        self.state = state
    }

    func restore() async {
        state = await api.refresh() ? .loggedIn : .loggedOut
    }

    func login(username: String, password: String) async throws {
        try await api.login(username: username, password: password)
        state = .loggedIn
    }

    func logout() async {
        await api.logout()
        state = .loggedOut
    }
}
