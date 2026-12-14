import Foundation
import Observation

/// Общие данные приложения: боты, счета, портфель. Один экземпляр на всё приложение (как `LiveUpdates`).
///
/// Зачем: раньше список ботов отдельно грузили четыре экрана — лишние запросы, и на разных экранах
/// данные могли на секунду расходиться. Теперь грузит только хранилище, экраны смотрят на него
/// и перерисовываются сами (`@Observable`). События ботов из WebSocket перечитывают его в одном месте
/// (`KandleApp`), а не на каждом экране.
@Observable
final class DataStore {
    /// nil — ещё не загружали.
    private(set) var bots: [Bot]?
    /// Те же боты с настройками целиком (сырой JSON) — шаблоны для «Новый бот».
    private(set) var templates: [TemplateBot] = []
    private(set) var accounts: [TradingAccount]?
    private(set) var portfolio: Portfolio?

    private(set) var botsError: String?
    private(set) var accountsError: String?
    private(set) var portfolioError: String?

    // идущая загрузка: второй вызов не шлёт второй запрос, а ждёт первый
    private var botsTask: Task<Void, Never>?
    private var portfolioTask: Task<Void, Never>?

    private let api = APIClient.shared

    func bot(id: Int) -> Bot? { bots?.first { $0.id == id } }

    // MARK: - Загрузка

    /// Боты. Один запрос — из него и список, и шаблоны с полными настройками.
    func loadBots() async {
        if let botsTask { return await botsTask.value }
        let task = Task {
            do {
                let data = try await api.getData("/api/bots/")   // слеш в конце обязателен, см. APIClient.send
                bots = try JSONDecoder.kandle.decode([Bot].self, from: data)
                templates = (try? JSONDecoder.kandle.decode([TemplateBot].self, from: data)) ?? []
                botsError = nil
            } catch {
                botsError = Self.message(error)
            }
        }
        botsTask = task
        await task.value
        botsTask = nil
    }

    func loadPortfolio() async {
        if let portfolioTask { return await portfolioTask.value }
        let task = Task {
            do {
                portfolio = try await api.get("/api/portfolio/exchanges")
                portfolioError = nil
            } catch {
                portfolioError = Self.message(error)
            }
        }
        portfolioTask = task
        await task.value
        portfolioTask = nil
    }

    /// Счета меняются редко (подключают на сайте) — без `force` грузим один раз.
    func loadAccounts(force: Bool = false) async {
        guard force || accounts == nil else { return }
        do {
            accounts = try await api.get("/api/terminal/accounts")
            accountsError = nil
        } catch {
            accountsError = Self.message(error)
        }
    }

    /// Событие бота (вход, добор, выход): перечитать то, что уже показывали.
    func refreshAfterBotEvent() async {
        let bots = Task { await loadBots() }          // оба запроса идут параллельно
        if portfolio != nil { await loadPortfolio() }
        await bots.value
    }

    /// Выход из аккаунта — чужие данные не должны остаться в памяти.
    func clear() {
        bots = nil; templates = []; accounts = nil; portfolio = nil
        botsError = nil; accountsError = nil; portfolioError = nil
    }

    private static func message(_ error: Error) -> String {
        (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
    }
}
