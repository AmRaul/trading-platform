import Foundation

/// Ошибка запроса к серверу — текст показываем пользователю как есть.
struct APIError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

/// Все запросы к kandle.tech идут через этот клиент.
///
/// Как устроен вход (так же, как на сайте):
/// - `/api/auth/login` возвращает access-токен (живёт недолго) в JSON
///   и refresh-cookie `kandle_refresh` (живёт 30 дней).
/// - Cookie iOS сохраняет сама (`HTTPCookieStorage`), в том числе между запусками приложения.
/// - Access-токен держим только в памяти; истёк — берём новый через `/api/auth/refresh`.
final class APIClient {
    static let shared = APIClient()

    private let baseURL = URL(string: "https://kandle.tech")!
    private let session = URLSession.shared
    private var accessToken: String?

    private struct TokenResponse: Decodable {
        let access_token: String
    }

    private struct ErrorResponse: Decodable {
        let detail: String
    }

    // MARK: - Вход и выход

    func login(username: String, password: String) async throws {
        let body = try JSONEncoder().encode(["username": username, "password": password])
        let data = try await send(path: "/api/auth/login", method: "POST", body: body, authorized: false)
        accessToken = try JSONDecoder().decode(TokenResponse.self, from: data).access_token
    }

    /// Новый access-токен по refresh-cookie. `false` — сессии нет, нужен вход.
    func refresh() async -> Bool {
        guard let data = try? await send(path: "/api/auth/refresh", method: "POST", authorized: false),
              let token = try? JSONDecoder().decode(TokenResponse.self, from: data) else {
            accessToken = nil
            return false
        }
        accessToken = token.access_token
        return true
    }

    func logout() async {
        _ = try? await send(path: "/api/auth/logout", method: "POST", authorized: false)
        accessToken = nil
    }

    /// Действующий access-токен для WebSocket; нет — пробуем обновить по cookie.
    func validAccessToken() async -> String? {
        if accessToken == nil { _ = await refresh() }
        return accessToken
    }

    // MARK: - Запросы с токеном

    /// GET с разбором JSON в нужный тип: `let bots: [Bot] = try await api.get("/api/bots")`.
    func get<T: Decodable>(_ path: String) async throws -> T {
        let data = try await send(path: path, method: "GET", authorized: true)
        do {
            return try JSONDecoder.kandle.decode(T.self, from: data)
        } catch {
            #if DEBUG
            print("[API] не разобрал \(path) как \(T.self): \(error)")
            #endif
            throw APIError(message: "Не удалось прочитать ответ сервера")
        }
    }

    /// GET без разбора — сырой JSON (график передаёт его прямо в страницу с библиотекой графиков).
    func getData(_ path: String) async throws -> Data {
        try await send(path: path, method: "GET", authorized: true)
    }

    /// POST без тела с разбором ответа (проверки, команды без параметров).
    func post<T: Decodable>(_ path: String) async throws -> T {
        let data = try await send(path: path, method: "POST", authorized: true)
        return try JSONDecoder.kandle.decode(T.self, from: data)
    }

    /// POST с JSON-телом и разбором ответа (создание бота возвращает созданного бота).
    func post<T: Decodable>(_ path: String, body: some Encodable) async throws -> T {
        let data = try await send(path: path, method: "POST", body: try JSONEncoder().encode(body), authorized: true)
        return try JSONDecoder.kandle.decode(T.self, from: data)
    }

    /// POST с JSON-телом; ответ не разбираем — важен только успех (иначе бросит APIError с текстом сервера).
    func post(_ path: String, body: some Encodable) async throws {
        try await post(path, json: try JSONEncoder().encode(body))
    }

    /// POST с уже готовым JSON.
    func post(_ path: String, json: Data) async throws {
        _ = try await send(path: path, method: "POST", body: json, authorized: true)
    }

    // MARK: - Низкий уровень

    /// Важно: путь писать ровно как в бэкенде, со слешем в конце, если он там есть (`/api/bots/`).
    /// Иначе сервер ответит редиректом 307, а iOS при редиректе выбрасывает заголовок
    /// `Authorization` — и запрос придёт без токена (401 "Not authenticated").
    private func send(path: String, method: String, body: Data? = nil,
                      authorized: Bool, retried: Bool = false) async throws -> Data {
        // путь может нести параметры после «?» (`/api/analytics/chart?bot_ids=1`):
        // appending(path:) закодировал бы «?» как часть пути, а relativeTo разбирает адрес целиком
        let url = URL(string: path, relativeTo: baseURL)?.absoluteURL ?? baseURL.appending(path: path)
        var request = URLRequest(url: url)
        request.httpMethod = method
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if authorized, let accessToken {
            request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        }

        let (data, response) = try await session.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        #if DEBUG
        // В консоль Xcode (⌘⇧Y): метод, путь, код ответа. Тело запроса не печатаем — там пароль.
        print("[API] \(method) \(path) → \(status)", status >= 400 ? String(decoding: data, as: UTF8.self) : "")
        #endif

        // 401 на обычном запросе — токен истёк: один раз обновляем и повторяем
        if status == 401, authorized, !retried, await refresh() {
            return try await send(path: path, method: method, body: body, authorized: true, retried: true)
        }
        guard (200..<300).contains(status) else {
            let detail = (try? JSONDecoder().decode(ErrorResponse.self, from: data))?.detail
            throw APIError(message: detail ?? "Ошибка сервера (\(status))")
        }
        return data
    }
}
