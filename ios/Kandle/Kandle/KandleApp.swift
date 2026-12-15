import SwiftUI

@main
struct KandleApp: App {
    @State private var session = Session()
    @State private var lock = AppLock()
    @State private var live = LiveUpdates()
    @State private var store = DataStore()
    @State private var terminal = TerminalStore()
    @Environment(\.scenePhase) private var scenePhase

    private var shouldBeLive: Bool {
        session.state == .loggedIn && !lock.isLocked && scenePhase == .active
    }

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
                .environment(live)
                .environment(store)
                .environment(terminal)
                // событие бота из WebSocket — перечитать общие данные один раз для всех экранов
                .onChange(of: live.botsVersion) { Task { await store.refreshAfterBotEvent() } }
                // вышли из аккаунта — данные прошлого входа из памяти убрать
                .onChange(of: session.state) { _, state in
                    if state == .loggedOut { store.clear(); terminal.clear() }
                }
                // приложение разблокировали по Face ID — торговля тоже открыта, второй раз не спрашиваем
                .onChange(of: lock.isLocked) { wasLocked, isLocked in
                    if wasLocked && !isLocked { terminal.grantAccess() }
                }
                // живой канал держим, только пока приложение открыто, вход выполнен и не заблокировано
                .onChange(of: shouldBeLive, initial: true) { _, on in
                    if on { live.start() } else { live.stop() }
                }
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
                    if phase == .background { lock.lock(); terminal.lockTrading() }
                    if phase == .active { Task { await lock.unlock() } }
                }
                .preferredColorScheme(.dark)   // как сайт — всегда тёмная тема
        }
    }
}
