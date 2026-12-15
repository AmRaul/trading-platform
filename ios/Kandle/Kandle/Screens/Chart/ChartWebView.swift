import SwiftUI
import WebKit

// MARK: - Встроенная страница с графиком

/// WKWebView с Chart/chart.html. Swift → страница: render(данные), updatePrice(цена), scrollToNow().
/// Страница → Swift: hover (свеча под пальцем), ready (страница загрузилась).
struct ChartWebView: UIViewRepresentable {
    let json: Data
    let price: Double?
    let toNow: Int
    @Binding var hoverTime: Int?

    func makeCoordinator() -> Coordinator { Coordinator(hoverTime: $hoverTime) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        let messages = WeakHandler(context.coordinator)     // через прокладку: иначе страница держит координатор вечно
        config.userContentController.add(messages, name: "hover")
        config.userContentController.add(messages, name: "ready")
        let web = WKWebView(frame: .zero, configuration: config)
        web.isOpaque = false
        web.backgroundColor = .black
        web.scrollView.isScrollEnabled = false              // жесты — графику, страница не прокручивается
        web.scrollView.bounces = false
        context.coordinator.web = web
        if let url = Bundle.main.url(forResource: "chart", withExtension: "html") {
            web.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
        }
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {
        context.coordinator.hoverTime = $hoverTime
        context.coordinator.apply(json: json, price: price, toNow: toNow)
    }

    static func dismantleUIView(_ web: WKWebView, coordinator: Coordinator) {
        web.configuration.userContentController.removeAllScriptMessageHandlers()
    }

    final class Coordinator: NSObject, WKScriptMessageHandler {
        var hoverTime: Binding<Int?>
        weak var web: WKWebView?
        private var ready = false
        private var shownJSON: Data?
        private var shownPrice: Double?
        private var shownToNow = 0
        private var pending: (json: Data, price: Double?, toNow: Int)?

        init(hoverTime: Binding<Int?>) { self.hoverTime = hoverTime }

        /// Отдаём странице только то, что изменилось: новые данные — перерисовка, новая цена — одна свеча.
        func apply(json: Data, price: Double?, toNow: Int) {
            guard ready, let web else { pending = (json, price, toNow); return }
            if json != shownJSON {
                shownJSON = json
                // JSON — валидный JavaScript-литерал, вставляем как есть
                web.evaluateJavaScript("render(\(String(decoding: json, as: UTF8.self)), \(ChartPalette.json))")
            }
            if let price, price != shownPrice {
                shownPrice = price
                web.evaluateJavaScript("updatePrice(\(price))")
            }
            if toNow != shownToNow {
                shownToNow = toNow
                web.evaluateJavaScript("scrollToNow()")
            }
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            switch message.name {
            case "ready":
                ready = true
                if let p = pending { pending = nil; apply(json: p.json, price: p.price, toNow: p.toNow) }
            case "hover":
                let t = (message.body as? NSNumber)?.intValue
                if hoverTime.wrappedValue != t { hoverTime.wrappedValue = t }
            default:
                break
            }
        }
    }

    /// WKUserContentController держит обработчик сильной ссылкой; прокладка держит координатор слабо.
    private final class WeakHandler: NSObject, WKScriptMessageHandler {
        weak var target: WKScriptMessageHandler?
        init(_ target: WKScriptMessageHandler) { self.target = target }
        func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
            target?.userContentController(c, didReceive: m)
        }
    }
}
