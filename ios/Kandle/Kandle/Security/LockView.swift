import SwiftUI

/// Экран блокировки поверх приложения: сразу предлагает Face ID, если отменить — кнопка повтора.
struct LockView: View {
    @Environment(AppLock.self) private var lock

    var body: some View {
        ZStack {
            Rectangle()
                .fill(.ultraThinMaterial)
                .ignoresSafeArea()

            VStack(spacing: 28) {
                CandlesLogo(height: 56)
                Text("kandle")
                    .font(.system(.largeTitle, design: .rounded, weight: .bold))

                Button {
                    Task { await lock.unlock() }
                } label: {
                    Label("Разблокировать", systemImage: lock.biometryIcon)
                }
                .buttonStyle(PrimaryButtonStyle())
                .frame(maxWidth: 280)
            }
        }
    }
}

/// Шторка на время, пока приложение неактивно: в переключателе приложений не видно балансов.
struct PrivacyCover: View {
    var body: some View {
        ZStack {
            Rectangle()
                .fill(.ultraThinMaterial)
                .ignoresSafeArea()
            CandlesLogo(height: 56)
        }
    }
}
