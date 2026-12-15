import SwiftUI

/// Общее поведение экранов с загрузкой: спиннер в первый раз, ошибка с кнопкой «Повторить».
/// Использование: `.loadState(isLoading: data == nil && error == nil, error: error) { await load() }`
extension View {
    func loadState(isLoading: Bool, error: String?, retry: @escaping () async -> Void) -> some View {
        overlay {
            if isLoading {
                ProgressView()
            } else if let error {
                ContentUnavailableView {
                    Label("Не загрузилось", systemImage: "wifi.exclamationmark")
                } description: {
                    Text(error)
                } actions: {
                    Button("Повторить") { Task { await retry() } }
                        .buttonStyle(.glassProminent)
                }
            }
        }
    }
}
