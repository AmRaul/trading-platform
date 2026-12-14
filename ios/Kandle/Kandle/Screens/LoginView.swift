import SwiftUI

struct LoginView: View {
    @Environment(Session.self) private var session

    @State private var username = ""
    @State private var password = ""
    @State private var isLoading = false
    @State private var errorText: String?

    private var canSubmit: Bool { !username.isEmpty && !password.isEmpty && !isLoading }

    var body: some View {
        ZStack {
            Background()

            VStack(spacing: 0) {
                Spacer()

                // Логотип и название
                VStack(spacing: 16) {
                    CandlesLogo(height: 64)
                    Text("kandle")
                        .font(.system(.largeTitle, design: .rounded, weight: .bold))
                    Text("Боты, позиции и портфель")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                .padding(.bottom, 48)

                // Поля
                VStack(spacing: 12) {
                    GlassField(title: "Логин", icon: "person", text: $username)
                        .textContentType(.username)
                        .keyboardType(.asciiCapable)

                    GlassField(title: "Пароль", icon: "lock", text: $password, isSecure: true)
                        .textContentType(.password)
                        .submitLabel(.go)
                        .onSubmit { Task { await submit() } }
                }

                // Ошибка
                if let errorText {
                    Label(errorText, systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundStyle(.danger)
                        .padding(.top, 12)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }

                // Кнопка
                Button {
                    Task { await submit() }
                } label: {
                    HStack(spacing: 8) {
                        Text("Войти")
                        Image(systemName: "arrow.right")
                            .font(.headline.weight(.bold))
                    }
                }
                .buttonStyle(PrimaryButtonStyle(isLoading: isLoading))
                .disabled(!canSubmit)
                .sensoryFeedback(.impact(weight: .light), trigger: isLoading) { _, new in new }
                .padding(.top, 28)

                Spacer()
                Spacer()
            }
            .padding(.horizontal, 28)
            .frame(maxWidth: 440)   // на iPad / в ландшафте форма не растягивается
        }
        .animation(.spring(duration: 0.35), value: errorText)
        .sensoryFeedback(.error, trigger: errorText) { _, new in new != nil }   // вибрация при ошибке
    }

    private func submit() async {
        guard canSubmit else { return }
        isLoading = true
        errorText = nil
        do {
            try await session.login(username: username.trimmingCharacters(in: .whitespaces),
                                    password: password)
        } catch {
            errorText = error.localizedDescription
        }
        isLoading = false
    }
}

/// Фон: тёмный с мягкими синим и зелёным пятнами.
private struct Background: View {
    var body: some View {
        MeshGradient(
            width: 3, height: 3,
            points: [
                [0, 0], [0.5, 0], [1, 0],
                [0, 0.5], [0.6, 0.4], [1, 0.5],
                [0, 1], [0.5, 1], [1, 1],
            ],
            colors: Brand.loginMesh
        )
        .ignoresSafeArea()
    }
}

#Preview {
    LoginView()
        .environment(Session(state: .loggedOut))
        .preferredColorScheme(.dark)
}
