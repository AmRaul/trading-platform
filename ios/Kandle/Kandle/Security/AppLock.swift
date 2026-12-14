import Foundation
import LocalAuthentication
import Observation

/// Блокировка приложения по Face ID (или коду телефона, если Face ID не сработал).
///
/// Когда блокируется:
/// - при запуске, если сессия восстановилась по cookie (вход по паролю = уже проверка, Face ID не нужен);
/// - когда приложение ушло в фон и вернулось.
@Observable
final class AppLock {
    var isLocked = false
    private var isAsking = false   // не показывать два запроса Face ID подряд

    /// Можно выключить в меню профиля; хранится в настройках телефона.
    var isEnabled: Bool = UserDefaults.standard.object(forKey: "faceIDEnabled") as? Bool ?? true {
        didSet { UserDefaults.standard.set(isEnabled, forKey: "faceIDEnabled") }
    }

    /// Что умеет телефон: Face ID, Touch ID или только код.
    var biometryName: String {
        let context = LAContext()
        _ = context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil)
        switch context.biometryType {
        case .faceID: return "Face ID"
        case .touchID: return "Touch ID"
        case .opticID: return "Optic ID"
        default: return "код-пароль"
        }
    }

    var biometryIcon: String {
        biometryName == "Touch ID" ? "touchid" : biometryName == "Face ID" ? "faceid" : "lock"
    }

    func lock() {
        if isEnabled { isLocked = true }
    }

    func unlock() async {
        guard isLocked, !isAsking else { return }
        isAsking = true
        defer { isAsking = false }
        if await Self.authenticate(reason: "Вход в kandle") {
            isLocked = false
        }
    }

    /// Проверка личности: Face ID, при неудаче — код телефона.
    /// Используется и для разблокировки, и как подтверждение действий с реальными деньгами.
    static func authenticate(reason: String) async -> Bool {
        let context = LAContext()
        context.localizedCancelTitle = "Отмена"
        var error: NSError?
        // нет ни биометрии, ни кода на телефоне — проверять нечем, пропускаем
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else { return true }
        return (try? await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason)) ?? false
    }
}
