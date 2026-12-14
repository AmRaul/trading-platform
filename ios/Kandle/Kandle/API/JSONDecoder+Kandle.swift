import Foundation

extension JSONDecoder {
    /// Декодер под даты сервера. FastAPI отдаёт ISO 8601 по-разному:
    /// "2026-12-14T10:00:00.123456", "...+00:00", "...Z" — время всегда UTC.
    static let kandle: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .custom { decoder in
            let text = try decoder.singleValueContainer().decodeString()
            if let date = parseServerDate(text) { return date }
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath,
                                                    debugDescription: "Непонятная дата: \(text)"))
        }
        return decoder
    }()
}

private func parseServerDate(_ text: String) -> Date? {
    // без часового пояса — значит UTC: дописываем "Z"
    let hasZone = text.hasSuffix("Z") || text.range(of: #"[+-]\d{2}:\d{2}$"#, options: .regularExpression) != nil
    var iso = hasZone ? text : text + "Z"
    // микросекунды (6 знаков) → миллисекунды (3), иначе ISO8601DateFormatter не разберёт
    iso = iso.replacingOccurrences(of: #"(\.\d{3})\d+"#, with: "$1", options: .regularExpression)

    let withFraction = ISO8601DateFormatter()
    withFraction.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    let plain = ISO8601DateFormatter()
    plain.formatOptions = [.withInternetDateTime]
    return withFraction.date(from: iso) ?? plain.date(from: iso)
}

private extension SingleValueDecodingContainer {
    func decodeString() throws -> String { try decode(String.self) }
}
