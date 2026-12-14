import SwiftUI

/// Индикатор живого канала: зелёная точка — данные обновляются сами, серая — только «потяни вниз».
struct LiveBadge: View {
    @Environment(LiveUpdates.self) private var live

    var body: some View {
        let (color, text): (Color, String) = switch live.status {
        case .online: (.profit, "live")
        case .connecting: (.warning, "…")
        case .offline: (.inactive, "офлайн")
        }
        HStack(spacing: 5) {
            Circle()
                .fill(color)
                .frame(width: 6, height: 6)
                .shadow(color: color, radius: live.status == .online ? 3 : 0)
            Text(text)
                .font(.caption2.weight(.semibold))
                .foregroundStyle(.secondary)
        }
        .padding(.horizontal, 4)
        .animation(.default, value: live.status)
    }
}
