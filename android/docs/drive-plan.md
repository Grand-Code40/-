# Google Диск 0.2.0 — план реализации

**Цель:** каждая запись сохраняется локально; аудио и готовый TXT отправляются в существующий архив только после решения для этой записи. Пользователь поручил доработать всё доступное, повторное утверждение типовых решений не требуется.

**Схема:** неизменяемый target (Drive permissionId + выбранный root ID) → атомарное per-record consent/upload состояние → WorkManager с сетью → AuthorizationClient drive.file → проверка identity/root → устойчивые remote IDs → отдельное подтверждение MD5/size/parent для WAV и TXT.

- Тесты до реализации: consent, destination binding, verified retry, wrong-parent/403, потерянный ответ, частичная пара и отмена.
- Backward-compatible JSON: отсутствующие upload поля = ASK/NONE, старый локальный архив не отправляется.
- Picker вызывается только явным действием пользователя; регистрация Android package+SHA1 выполняется отдельно, Desktop токены не читаются.
- Подключение аккаунта/папки не отправляет архив. После первой настройки отдельно подтверждается конкретный звонок и назначение.
- При смене target старые запросы не переносятся: требуется явное решение; remote evidence сохраняется до него.
- IDs выделяются и сохраняются до create/upload. Retry проверяет MD5/size/parent; 409/lost response не создаёт новую пару.
- Уведомление после WAV: «Отправить после обработки» / «Оставить на телефоне». Dismiss ничего не меняет.
- Нет транскриптов/токенов в журнале. Токен хранит Google Play services; наша копия живёт только в памяти запроса.
- Сборка/MockWebServer только на D:\DrawingAI_runs\android-drive-2026-11-09. Реальные Google Drive и телефон не изменяются.

Авторизация: [Android Identity](https://developer.android.com/identity/authorization), [официальный Android Picker](https://developers.google.com/workspace/drive/picker/guides/desktop-mobile-picker). Версия Google Play services auth 22.0.0 проверяется по локальному AAR.
