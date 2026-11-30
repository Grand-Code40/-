# Транскрипция звонков: актуальный технический план

**Цель:** пользователь включает приложение, звонит обычной SIM-звонилкой; постоянное уведомление сообщает «Ожидает звонка» или «Идёт запись». После завершения — русский офлайн-текст. Google Диск получает аудио + TXT только по отдельному решению для этой записи.

**Изменение 2026-11-09:** ручной экспорт/импорт, SIP и отдельный микрофонный пилот сняты. Проверяется реальный SIM-звонок на том же Nothing Phone (2), через штатный «Телефон». В Android нет публичного API обычной APK для телефонных TX/RX; пользователь выбрал проверку с явно подключённым Shizuku. Телефон не изменён, ничего на него не установлено: испытатель — владелец.

**Текущий объём:** проверочная APK с фоновым ожиданием SIM-вызова, привилегированным захватом VOICE_CALL, WAV, локальным ASR и архивом с плеером/текстом. Google Drive отложен, его кнопок и сетевой отправки нет. Instrumentation smoke-test проверяет ASR на контролируемом WAV отдельно от проверки звонка.

**Стек:** Kotlin 2.0.21, Android Views, AGP 8.7.3, Gradle 8.9, JDK 17, minSdk 31 / compileSdk 35 / targetSdk 35, sherpa-onnx 2.0.1, Shizuku API/provider 13.1.5, WorkManager 2.10.0. Модель — GigaAM v3 E2E CTC int8 с пунктуацией, напрямую из APK assets. Сеть и регистрация для ASR не нужны.

- [x] Тесты написаны до ядра; RED подтверждён Kotlin-компилятором (реализации отсутствовали).
- [x] `AudioCore.kt`: потоковый ресемплинг, 25-секундные фрагменты с разрезом по тишине, временные границы.
- [x] `WavPcmReader.kt`: PCM/float32 RIFF/WAVE, downmix, обнаружение усечённого файла.
- [x] `AndroidAudioDecoder.kt`: MediaExtractor/MediaCodec для остальных доступных на Android аудиоформатов, закрытие ресурсов и отмена.
- [x] `GigaAmTranscriber.kt`: настоящий sherpa recognizer, локальная модель, освобождение native ресурсов.
- [x] GREEN: 13 unit tests, Android compilation и signed debug APK. Проверено совпадение app/src с исходниками сборочного снимка.
- [ ] Instrumentation smoke-test для встроенной модели/контролируемого WAV — требуется устройство/эмулятор; пока не запускался.
- [x] `ShellRecorder`: Shizuku UserService, проверка UID вызывающего приложения, shell attribution, VOICE_CALL без MIC fallback. Создаёт pipe и возвращает read-end; сам не открывает private-файлы приложения.
- [x] `RecordingService`: включение пользователем из Activity, foreground specialUse, READ_PHONE_STATE, события обеих SIM, OFFHOOK/IDLE, обработка RINGING/call waiting, явные ошибки и восстановление доступа. «Идёт запись» только после ненулевого сигнала и записи данных в WAV.
- [x] Локальный атомарный архив и последовательная WorkManager-очередь. Исходное аудио сохраняется при ошибке; пустой вывод ASR не выдаётся за готовый текст.
- [x] Native UI по Astra Max: графит, встроенный IBM Plex Sans, список, состояние, плеер и текст. Уведомления обязательны для включения фонового режима.
- [ ] Проверка реального TX/RX, background/lockscreen, повторного вызова и остановки на Nothing Phone (2) — владельцем после установки APK.
- [ ] Google Диск с per-record consent/OAuth/идемпотентной парой audio+TXT — после успешного пилота записи.

**Интерфейс:** `GigaAmTranscriber(context).transcribe(audioFile, cancelled, onSegment): Transcript`; создать/вызвать/закрыть в фоновом потоке, один экземпляр за раз. Возвращаемый `Transcript.text` — завершённый результат. `onSegment` — черновой фрагмент; при ошибке/отмене он не становится готовым результатом.

Все исходники изолированы в `android/`, Git не создаётся. APK, SDK, Gradle, временные данные и тесты — `D:\DrawingAI_runs\android-transcriber-2026-11-09`. Build properties: `sherpaAar`, `modelDir`, `fontDir`, `outputRoot`, `debugKeystore`, `fixtureWav` (instrumentation).

Пределы: сборка и unit tests не доказывают получение обеих сторон на телефоне. Поддержка VOICE_CALL зависит от OEM/прошивки; при ошибке нет запасного микрофонного режима. Shizuku может потребовать перезапуска после reboot. Включение записи не сохраняется после перезапуска процесса/телефона. ASR точность, скорость и память зависят от устройства; разрез без паузы может повредить пограничное слово. Ресемплер использует усреднение, не студийный sinc-фильтр. WAV занимает около 115 МБ/час. Windows-приложение не затрагивается.

**Основания:** [Android VOICE_CALL](https://developer.android.com/reference/android/media/MediaRecorder.AudioSource#VOICE_CALL), [Shizuku API](https://github.com/RikkaApps/Shizuku-API), [AOSP shell permissions](https://android.googlesource.com/platform/frameworks/base/+/master/packages/Shell/AndroidManifest.xml), [scrcpy sources](https://github.com/Genymobile/scrcpy/blob/master/doc/audio.md). GPL-код не копировался; shell recorder написан отдельно с публичными AudioRecord/AttributionSource API.
