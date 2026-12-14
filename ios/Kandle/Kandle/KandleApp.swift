import SwiftUI

@main
struct KandleApp: App {
    @State private var session = Session()
    @State private var lock = AppLock()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            ContentView()
                .overlay {
                    if session.state == .loggedIn && lock.isLocked {
                        LockView()
                    } else if scenePhase != .active && session.state == .loggedIn {
                        PrivacyCover()
                    }
                }
                .environment(session)
                .environment(lock)
                .task {
                    await session.restore()
                    // сессия поднялась сама по cookie — пароль не вводили, значит спросить Face ID
                    if session.state == .loggedIn {
                        lock.lock()
                        await lock.unlock()
                    }
                }
                .onChange(of: scenePhase) { _, phase in
                    // ушли в фон — заблокировать; вернулись — сразу спросить Face ID
                    if phase == .background { lock.lock() }
                    if phase == .active { Task { await lock.unlock() } }
                }
                .preferredColorScheme(.dark)   // как сайт — всегда тёмная тема
        }
    }
}
