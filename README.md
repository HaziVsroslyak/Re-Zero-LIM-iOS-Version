# Re:Zero Lost in Memories — iOS Edition (ReCollectioN)

Порт оффлайн-версии визуальной новеллы **Re:Zero Lost in Memories** с локализацией **ReCollectioN** для запуска на **iPhone / iPad** в виде нативного iOS-приложения (Capacitor + WKWebView) или через локальный веб-сервер.

> **Благодарности (Credits):**
> - **[@Kumiko7](https://github.com/Kumiko7)** — за воссоздание и сохранение игры ([rezelos-port](https://github.com/Kumiko7/rezelos-port)).
> - **[@Jokerister](https://github.com/Jokerister)** — за аддон локализации и интерфейс ([ReCollectioN](https://github.com/Jokerister/ReCollectioN)).

---

## Возможности iOS-версии

- **Полностью автономная работа на iPhone / iPad** — все ассеты, Live2D-модели, фоны и озвучка упакованы прямо в `.ipa`, ПК и интернет после установки не требуются.
- **3 варианта локализации:**
  - `ru-en` — Русский + English
  - `ru-ja` — Русский + 日本語
  - `en-ja` — English + 日本語
- **2 режима совместимости медиа:**
  - `native184` — для **iOS 18.4+** (нативное воспроизведение Ogg Opus).
  - `compat` — для **iOS 18.3 и ниже** (автоматическая перекодировка `.ogg` → `.m4a` AAC и `.webm` → `.mp4` H.264).
- **Адаптация под iOS WebKit:**
  - Исправлена обработка касаний PIXI v6: **1 палец** — листать диалоги, **2 пальца** — скрыть/показать интерфейс.
  - Встроенная кнопка **`Aa`** для настройки размера шрифта (`65%–115%`) и автоподжатие длинных строк, чтобы текст не выходил за рамки.
  - Оптимизация памяти и GPU под iPhone (лимит Cubism Core 32 МБ, отключение `preserveDrawingBuffer` и тяжёлого CSS-блюра, фикс пропадания звука в WebKit).
  - Поддержка `safe-area` (Dynamic Island / Home Indicator) и локальные сохранения на устройстве.

---

## Установка на iPhone / iPad

Подробная пошаговая инструкция с картинками (через **SideStore** без сертификата и через **GBox** с сертификатом):
👉 **[Руководство по установке — INSTALL_IOS.md](INSTALL_IOS.md)**

---

## Сборка `.ipa` через GitHub Actions (без Mac)

1. Откройте вкладку **Actions** → **Build iOS IPA (Capacitor)** → **Run workflow**.
2. Выберите параметры:
   - **`langs`**: `ru-en`, `en-ja`, `ru-ja` или `all`
   - **`media`**: `native184` (iOS 18.4+), `compat` (iOS ≤ 18.3) или `both`
   - **`bundle_assets`**: `true` (автоматически скачает базу и аддон для автономного `.ipa`)
3. После завершения сборки скачайте `.ipa` из раздела **Artifacts**.

---

## Локальный запуск по Wi-Fi (для теста с ПК)

```powershell
node serve.mjs
```
Сервер выведет локальный адрес (например, `http://192.168.0.111:5180/`), который можно открыть в Safari на iPhone в той же Wi-Fi сети.
