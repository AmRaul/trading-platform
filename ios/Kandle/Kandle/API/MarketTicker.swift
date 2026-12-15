import Foundation

/// Последняя цена и изменение за сутки — напрямую с публичного API биржи, без ключей и без нашего сервера
/// (как сайт: рыночные данные браузер берёт у биржи сам).
///
/// Источник — биржа счёта: Bitget для счёта Bitget, иначе Bybit (Cryptorg торгует на Bybit).
/// На этапе 3 цену будет присылать WebSocket биржи, это — простой опрос.
struct MarketTicker: Equatable {
    let symbol: String
    let last: Double
    let changePercent: Double?

    static func fetch(symbol: String, source: String) async throws -> MarketTicker {
        source == "bitget" ? try await bitget(symbol) : try await bybit(symbol)
    }

    // bytick — запасной адрес Bybit: в некоторых сетях api.bybit.com не открывается
    private static let bybitHosts = ["https://api.bybit.com", "https://api.bytick.com"]

    private static func bybit(_ symbol: String) async throws -> MarketTicker {
        struct Reply: Decodable {
            let retCode: Int
            let result: Result?
            struct Result: Decodable { let list: [Row] }
            struct Row: Decodable { let lastPrice: String; let price24hPcnt: String? }
        }
        var lastError: Error = URLError(.badServerResponse)
        for host in bybitHosts {
            do {
                let reply: Reply = try await get("\(host)/v5/market/tickers?category=linear&symbol=\(symbol)")
                guard reply.retCode == 0, let row = reply.result?.list.first, let last = Double(row.lastPrice) else {
                    throw URLError(.cannotParseResponse)
                }
                return MarketTicker(symbol: symbol, last: last, changePercent: row.price24hPcnt.flatMap(Double.init).map { $0 * 100 })
            } catch {
                lastError = error
            }
        }
        throw lastError
    }

    private static func bitget(_ symbol: String) async throws -> MarketTicker {
        struct Reply: Decodable {
            let data: [Row]?
            struct Row: Decodable { let lastPr: String; let change24h: String? }
        }
        let reply: Reply = try await get("https://api.bitget.com/api/v2/mix/market/ticker?symbol=\(symbol)&productType=USDT-FUTURES")
        guard let row = reply.data?.first, let last = Double(row.lastPr) else { throw URLError(.cannotParseResponse) }
        return MarketTicker(symbol: symbol, last: last, changePercent: row.change24h.flatMap(Double.init).map { $0 * 100 })
    }

    private static func get<T: Decodable>(_ url: String) async throws -> T {
        guard let url = URL(string: url) else { throw URLError(.badURL) }
        var request = URLRequest(url: url)
        request.timeoutInterval = 8
        let (data, _) = try await URLSession.shared.data(for: request)
        return try JSONDecoder().decode(T.self, from: data)
    }
}
